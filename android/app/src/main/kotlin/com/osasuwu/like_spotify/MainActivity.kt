package com.osasuwu.like_spotify

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.localbroadcastmanager.content.LocalBroadcastManager
import io.flutter.embedding.android.FlutterActivity
import io.flutter.embedding.engine.FlutterEngine
import io.flutter.plugin.common.EventChannel
import io.flutter.plugin.common.MethodChannel
import java.util.concurrent.ExecutorService
import java.util.concurrent.Executors

class MainActivity : FlutterActivity(), EventChannel.StreamHandler {
	private var eventSink: EventChannel.EventSink? = null
	private var localReceiver: BroadcastReceiver? = null

	companion object {
		/** Session confirm (~2 s) + worst-case token, search, rate and extra-action calls. */
		private const val YTM_LIKE_WAKE_LOCK_MS = 60_000L

		/**
		 * Off-main-thread runner for YouTube Music likes. Process-wide (not per
		 * activity) so a like in flight survives an activity recreate.
		 */
		private val ytmLikeExecutor: ExecutorService = Executors.newSingleThreadExecutor()

		/** Error code for a channel call whose arguments make no sense. */
		private const val INVALID_ARGS = "invalid_args"
	}

	override fun configureFlutterEngine(flutterEngine: FlutterEngine) {
		super.configureFlutterEngine(flutterEngine)

		// Every app run drops the local counters past 180 days (#328). A sweep
		// that throws must not keep the app from starting.
		runCatching { LocalCounters.expire(prefs(), System.currentTimeMillis()) }
		// And settles a counter-sheet write a killed run left on the wire (#340).
		runCatching { SpotifyDataPurge.schedule(applicationContext) }

		MethodChannel(
			flutterEngine.dartExecutor.binaryMessenger,
			AppConstants.CHANNEL_SERVICE
		).setMethodCallHandler { call, result ->
			when (call.method) {
				"startService" -> {
					// false = the system refused the start; the Dart side re-reads
					// `isServiceEnabled`, which now answers honestly.
					result.success(startListenerService())
				}

				"stopService" -> {
					stopListenerService()
					result.success(true)
				}

				"isServiceEnabled" -> {
					// The saved flag is the user's wish; after an update or an
					// OEM-refused boot start nothing runs behind it (#304).
					val enabled = prefs().getBoolean(AppConstants.KEY_SERVICE_ENABLED, false)
					result.success(
						ListenerResume.isListening(
							enabled = enabled,
							running = MediaButtonForegroundService.isRunning,
							start = ::startListenerService,
						)
					)
				}

				"setTriggerConfig" -> {
					val pattern = call.argument<String>("pattern") ?: "pause,play"
					val window = call.argument<Int>("windowMs")?.toLong() ?: 1000L
					val debounce = call.argument<Int>("debounceMs")?.toLong() ?: 650L
					val volume = call.argument<Int>("feedbackVolume") ?: AppConstants.DEFAULT_FEEDBACK_VOLUME
					prefs().edit()
						.putString(AppConstants.KEY_PATTERN, pattern)
						.putLong(AppConstants.KEY_WINDOW_MS, window)
						.putLong(AppConstants.KEY_DEBOUNCE_MS, debounce)
						.putInt(AppConstants.KEY_FEEDBACK_VOLUME, volume)
						.putBoolean(
							AppConstants.KEY_TRIPLE_TAP_ENABLED,
							call.argument<Boolean>("tripleTapEnabled") ?: false
						)
						.apply()
					// A running service takes or lets go of the media keys now (#158).
					LocalBroadcastManager.getInstance(this)
						.sendBroadcastSync(Intent(AppConstants.ACTION_TRIPLE_TAP_CHANGED))
					result.success(true)
				}

				"syncSpotifyTokens" -> {
					val accessToken = call.argument<String>("accessToken")
					val refreshToken = call.argument<String>("refreshToken")
					val expiresAt = call.argument<Int>("expiresAtEpochSec")?.toLong() ?: 0L
					val clientId = call.argument<String>("clientId")

					prefs().edit()
						.putString(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN, accessToken)
						.putString(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN, refreshToken)
						.putLong(AppConstants.KEY_SPOTIFY_EXPIRES_AT, expiresAt)
						.putString(AppConstants.KEY_SPOTIFY_CLIENT_ID, clientId)
						// Working tokens: whatever sign-in ended, this one has not (#344).
						.remove(AppConstants.KEY_SPOTIFY_SIGN_IN_ENDED)
						.apply()
					MediaButtonForegroundService.notifyListenerStateChanged(applicationContext)
					result.success(true)
				}

				// The background half's Spotify tokens, null with no sign-in. Dart
				// asks when Spotify refuses its own: a background refresh may have
				// replaced them since (#344).
				"readSpotifyTokens" -> {
					val accessToken = prefs().getString(AppConstants.KEY_SPOTIFY_ACCESS_TOKEN, null)
					val refreshToken = prefs().getString(AppConstants.KEY_SPOTIFY_REFRESH_TOKEN, null)
					if (accessToken.isNullOrBlank() || refreshToken.isNullOrBlank()) {
						result.success(null)
					} else {
						result.success(
							mapOf(
								"accessToken" to accessToken,
								"refreshToken" to refreshToken,
								"expiresAtEpochSec" to prefs().getLong(AppConstants.KEY_SPOTIFY_EXPIRES_AT, 0L),
							)
						)
					}
				}

				// Spotify ended the sign-in, as Dart found out (#344).
				"endSpotifySignIn" -> {
					SpotifySignIn.end(prefs())
					MediaButtonForegroundService.notifyListenerStateChanged(applicationContext)
					result.success(true)
				}

				"clearSpotifyUserId" -> {
					// The id is cached here with no expiry and keys the shared
					// like counter's rows, so an account change has to drop it
					// or the new account's likes land on the old account's row.
					prefs().edit()
						.remove(AppConstants.KEY_SPOTIFY_USER_ID)
						.apply()
					result.success(true)
				}

				// A Spotify disconnect (#323, Terms V.8): every local record with a
				// Spotify id goes now, the user's counter-sheet rows as soon as the
				// sheet answers. Answers whether that sheet deletion is pending.
				"purgeSpotifyData" -> {
					SpotifyLikeWorker.cancel(applicationContext)
					val pending = SpotifyDataPurge.forgetLocal(
						prefs(),
						call.argument<String>("userId"),
						System.currentTimeMillis(),
					)
					SpotifyDataPurge.schedule(applicationContext)
					result.success(pending)
				}

				// A counter-sheet write Dart is about to send, and its end (#340):
				// a disconnect in between owes the user's rows again.
				"beginSpotifySheetWrite" -> {
					val userId = call.argument<String>("userId")?.takeIf { it.isNotBlank() }
					val spreadsheetId = call.argument<String>("spreadsheetId")?.takeIf { it.isNotBlank() }
					if (userId == null || spreadsheetId == null) {
						result.success(null)
					} else {
						result.success(
							SpotifyDataPurge.beginSheetWrite(prefs(), userId, spreadsheetId, System.currentTimeMillis()),
						)
					}
				}

				"endSpotifySheetWrite" -> {
					val lease = call.argument<String>("lease")
					if (lease != null && SpotifyDataPurge.endSheetWrite(prefs(), lease, System.currentTimeMillis())) {
						SpotifyDataPurge.schedule(applicationContext)
					}
					result.success(null)
				}

				"isSpotifySheetPurgePending" -> {
					// Queued again here in case a force-stop dropped the run.
					SpotifyDataPurge.schedule(applicationContext)
					result.success(SpotifyDataPurge.pending(prefs()).isNotEmpty())
				}

				"syncYouTubeMusicTokens" -> {
					// Epoch ms exceeds Int range, so the channel delivers a Long;
					// read it as Number to accept either.
					val expiresAt = call.argument<Number>("expiresAtEpochMs")?.toLong() ?: 0L
					val editor = prefs().edit()
						.putString(AppConstants.KEY_YTM_ACCESS_TOKEN, call.argument<String>("accessToken"))
						.putString(AppConstants.KEY_YTM_REFRESH_TOKEN, call.argument<String>("refreshToken"))
						.putLong(AppConstants.KEY_YTM_TOKEN_EXPIRES_AT, expiresAt)
						.putString(AppConstants.KEY_YTM_CLIENT_ID, call.argument<String>("clientId"))
						.putString(AppConstants.KEY_YTM_CLIENT_SECRET, call.argument<String>("clientSecret"))
					val userSub = call.argument<String>("userSub")
					if (userSub.isNullOrEmpty()) {
						editor.remove(AppConstants.KEY_YTM_USER_SUB)
					} else {
						editor.putString(AppConstants.KEY_YTM_USER_SUB, userSub)
					}
					editor.apply()
					result.success(true)
				}

				"clearYouTubeMusicTokens" -> {
					prefs().edit()
						.remove(AppConstants.KEY_YTM_ACCESS_TOKEN)
						.remove(AppConstants.KEY_YTM_REFRESH_TOKEN)
						.remove(AppConstants.KEY_YTM_TOKEN_EXPIRES_AT)
						.remove(AppConstants.KEY_YTM_CLIENT_ID)
						.remove(AppConstants.KEY_YTM_CLIENT_SECRET)
						.remove(AppConstants.KEY_YTM_USER_SUB)
						.apply()
					result.success(true)
				}

				"isIgnoringBatteryOptimizations" -> {
					val powerManager = getSystemService(Context.POWER_SERVICE) as PowerManager
					result.success(powerManager.isIgnoringBatteryOptimizations(packageName))
				}

				"openIgnoreBatteryOptimizationsSettings" -> {
					val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
						data = Uri.parse("package:$packageName")
					}
					safeStart(intent)
					result.success(true)
				}

				"openBatteryOptimizationSettings" -> {
					safeStart(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
					result.success(true)
				}

				"openNotificationSettings" -> {
					if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
						val intent = Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).apply {
							putExtra(Settings.EXTRA_APP_PACKAGE, packageName)
						}
						safeStart(intent)
					} else {
						val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
							data = Uri.parse("package:$packageName")
						}
						safeStart(intent)
					}
					result.success(true)
				}

				"isNotificationListenerEnabled" -> {
					val enabled = PlaybackNotificationListenerService.isEnabled(this)
					// The app asks on startup and every time the user rechecks —
					// the cheapest moment to catch a grant that changed while the
					// service was running and re-word its notification. Revocation
					// does not always reach onListenerDisconnected.
					MediaButtonForegroundService.notifyListenerStateChanged(this)
					result.success(enabled)
				}

				"getTripleTapStatus" -> {
					// The screen reads this when it opens, after a Save and on Check
					// again, any of which may follow the adb grant: let a running
					// service retry its registration first, so the line reflects the
					// retry. A fresh registration answers CHECKING until its slot
					// probe ends; the screen reads again for that (#158).
					LocalBroadcastManager.getInstance(this)
						.sendBroadcastSync(Intent(AppConstants.ACTION_TRIPLE_TAP_CHANGED))
					result.success(TripleTapListener.status(this).wire)
				}

				"openNotificationListenerSettings" -> {
					safeStart(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
					result.success(true)
				}

				"isMiuiDevice" -> {
					val manufacturer = Build.MANUFACTURER.lowercase()
					result.success(manufacturer.contains("xiaomi") || manufacturer.contains("redmi") || manufacturer.contains("poco"))
				}

				"openMiuiAutostartSettings" -> {
					val intent = Intent("miui.intent.action.OP_AUTO_START").apply {
						addCategory(Intent.CATEGORY_DEFAULT)
					}
					safeStart(intent)
					result.success(true)
				}

				"setMusicProvider" -> {
					val provider = MusicProvider.fromId(call.argument<String>("provider"))
					prefs().edit()
						.putString(AppConstants.KEY_MUSIC_PROVIDER, provider.id)
						.apply()
					result.success(true)
				}

				"setMusicRoutingMode" -> {
					// Stored separately from the picked provider: an install
					// upgraded from a build without this key stays on "picker".
					val mode = MusicRoutingMode.fromId(call.argument<String>("mode"))
					prefs().edit()
						.putString(AppConstants.KEY_MUSIC_ROUTING_MODE, mode.id)
						.apply()
					result.success(true)
				}

				"getMusicSessions" -> {
					// Both lists are empty without notification access, which
					// is the honest answer, not an error.
					result.success(
						mapOf(
							"playing" to MusicProvider.playing(this).map { it.id },
							"lastPlaying" to MusicProvider.lastPlaying(this)?.id
						)
					)
				}

				"isMusicAppInstalled" -> {
					val provider = MusicProvider.fromId(call.argument<String>("provider"))
					val installed = try {
						packageManager.getPackageInfo(provider.packageName, 0)
						true
					} catch (_: Exception) {
						false
					}
					result.success(installed)
				}

				"openMusicApp" -> {
					val provider = MusicProvider.fromId(call.argument<String>("provider"))
					val launchIntent = packageManager.getLaunchIntentForPackage(provider.packageName)
					if (launchIntent != null) {
						safeStart(launchIntent)
						result.success(true)
					} else {
						result.success(false)
					}
				}

				"setRuleConfig" -> {
					val archiveRemoveEnabled = call.argument<Boolean>("archiveRemoveEnabled") ?: false
					val archiveName = call.argument<String>("archivePlaylistName")?.trim().orEmpty()
					val bestEnabled = call.argument<Boolean>("bestEnabled") ?: false
					val bestName = call.argument<String>("bestPlaylistName")?.trim().orEmpty()
					val bestThreshold = call.argument<Int>("bestThreshold")
						?.takeIf { it >= 1 }
						?: AppConstants.DEFAULT_BEST_THRESHOLD
					val followArtistEnabled = call.argument<Boolean>("followArtistEnabled") ?: false
					val followArtistThreshold = call.argument<Int>("followArtistThreshold")
						?.takeIf { it >= 1 }
						?: AppConstants.DEFAULT_FOLLOW_ARTIST_THRESHOLD
					val likeCooldownEnabled = call.argument<Boolean>("likeCooldownEnabled") ?: true
					val likeDestination = call.argument<String>("likeDestination")
						?: LikeDestination.DEFAULT.id
					val likePlaylistName = call.argument<String>("likePlaylistName")?.trim().orEmpty()
					val likeCooldownMinutes = call.argument<Int>("likeCooldownMinutes")
						?.takeIf { it >= 0 }
						?: AppConstants.DEFAULT_LIKE_COOLDOWN_MINUTES

					prefs().edit()
						.putBoolean(AppConstants.KEY_RULE_ARCHIVE_REMOVE_ENABLED, archiveRemoveEnabled)
						.putString(AppConstants.KEY_RULE_ARCHIVE_PLAYLIST_NAME, archiveName)
						.putBoolean(AppConstants.KEY_RULE_BEST_ENABLED, bestEnabled)
						.putString(AppConstants.KEY_RULE_BEST_PLAYLIST_NAME, bestName)
						.putInt(AppConstants.KEY_RULE_BEST_THRESHOLD, bestThreshold)
						.putBoolean(AppConstants.KEY_RULE_FOLLOW_ARTIST_ENABLED, followArtistEnabled)
						.putInt(AppConstants.KEY_RULE_FOLLOW_ARTIST_THRESHOLD, followArtistThreshold)
						.putBoolean(AppConstants.KEY_RULE_LIKE_COOLDOWN_ENABLED, likeCooldownEnabled)
						.putInt(AppConstants.KEY_RULE_LIKE_COOLDOWN_MINUTES, likeCooldownMinutes)
						.putString(AppConstants.KEY_RULE_LIKE_DESTINATION, likeDestination)
						.putString(AppConstants.KEY_RULE_LIKE_PLAYLIST_NAME, likePlaylistName)
						.apply()
					result.success(true)
				}

				"setLikeCounterConfig" -> {
					val expiresAt = call.argument<Number>("expiresAtEpochMs")?.toLong() ?: 0L
					prefs().edit()
						.putString(
							AppConstants.KEY_COUNTER_SPREADSHEET_ID,
							call.argument<String>("spreadsheetId") ?: "",
						)
						.putString(
							AppConstants.KEY_COUNTER_CLIENT_ID,
							call.argument<String>("clientId") ?: "",
						)
						.putString(
							AppConstants.KEY_COUNTER_CLIENT_SECRET,
							call.argument<String>("clientSecret") ?: "",
						)
						.putString(
							AppConstants.KEY_COUNTER_ACCESS_TOKEN,
							call.argument<String>("accessToken") ?: "",
						)
						.putString(
							AppConstants.KEY_COUNTER_REFRESH_TOKEN,
							call.argument<String>("refreshToken") ?: "",
						)
						.putLong(AppConstants.KEY_COUNTER_TOKEN_EXPIRES_AT, expiresAt)
						.apply()
					result.success(true)
				}

				// Events produced while no Flutter engine was attached. Reading
				// them clears the buffer, so Dart has to persist what it gets;
				// see `BackgroundLog.drain`.
				"drainBackgroundLogs" -> {
					result.success(BackgroundLog.drain(this))
				}

				"playFeedbackTone" -> {
					val success = call.argument<Boolean>("success") ?: true
					FeedbackPlayer.play(this, success)
					result.success(true)
				}

				// Session-first YouTube Music like; Dart owns the tone and log line.
				"likeYouTubeMusic" -> {
					val appContext = applicationContext
					val power = getSystemService(Context.POWER_SERVICE) as PowerManager
					val wakeLock = power.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "LikeSpotify:ytmusic-like-ui")
					wakeLock.setReferenceCounted(false)
					wakeLock.acquire(YTM_LIKE_WAKE_LOCK_MS)
					ytmLikeExecutor.execute {
						var extras: (() -> Unit)? = null
						try {
							val reply = try {
								val liker = YouTubeMusicLiker(appContext)
								val liked = liker.like()
								// A counter failure never turns the like into a failure.
								val outcome = runCatching { liker.count(liked) }.getOrDefault(liked)
								extras = { liker.extraActions(outcome) }
								outcome.toChannelMap()
							} catch (e: Exception) {
								mapOf("outcome" to "failed", "message" to (e.message ?: "unexpected error"))
							}
							runOnUiThread { result.success(reply) }
							// Dart has its answer; the opt-in extras are slower still and
							// only ever log, so they run after the reply.
							runCatching { extras?.invoke() }
						} finally {
							if (wakeLock.isHeld) wakeLock.release()
						}
					}
				}

				// ---- Local like bookkeeping ----------------------------------
				//
				// The counters live in this process's SharedPreferences and
				// nowhere else (see [LocalCounters]). Dart used to keep its own
				// copies in the `shared_preferences` store, so a like made in the
				// app and a like made with the media button counted into two maps
				// that never met (#197). These calls are how Dart reaches the one
				// that counts.
				"incrementLocalCount" -> {
					val kind = LocalCounters.Kind.fromId(call.argument<String>("kind"))
					val id = call.argument<String>("id")?.takeIf { it.isNotBlank() }
					if (kind == null || id == null) {
						result.error(INVALID_ARGS, "incrementLocalCount needs kind \"track\" or \"artist\" and a non-blank id", null)
					} else {
						result.success(LocalCounters.increment(counterPrefs(), kind, id))
					}
				}

				// The follow-artist fallback when there is no shared sheet: how
				// many distinct tracks by the artist this device has seen liked
				// (#243). The like tally is incrementLocalCount's, apart.
				"recordLocalArtistTrack" -> {
					val id = call.argument<String>("id")?.takeIf { it.isNotBlank() }
					val trackId = call.argument<String>("trackId")?.takeIf { it.isNotBlank() }
					if (id == null || trackId == null) {
						result.error(INVALID_ARGS, "recordLocalArtistTrack needs a non-blank id and trackId", null)
					} else {
						result.success(LocalCounters.recordArtistTrack(counterPrefs(), id, trackId))
					}
				}

				"getLocalCount" -> {
					val kind = LocalCounters.Kind.fromId(call.argument<String>("kind"))
					val id = call.argument<String>("id")?.takeIf { it.isNotBlank() }
					if (kind == null || id == null) {
						result.error(INVALID_ARGS, "getLocalCount needs kind \"track\" or \"artist\" and a non-blank id", null)
					} else {
						result.success(LocalCounters.count(counterPrefs(), kind, id))
					}
				}

				"loadLocalCounts" -> {
					val kind = LocalCounters.Kind.fromId(call.argument<String>("kind"))
					if (kind == null) {
						result.error(INVALID_ARGS, "loadLocalCounts needs kind \"track\" or \"artist\"", null)
					} else {
						result.success(LocalCounters.counts(counterPrefs(), kind))
					}
				}

				// Null means the track has never been liked, which is not an
				// error: the cooldown rule asks this before every like.
				"getLastLikedAt" -> {
					val id = call.argument<String>("id")?.takeIf { it.isNotBlank() }
					if (id == null) {
						result.error(INVALID_ARGS, "getLastLikedAt needs a non-blank id", null)
					} else {
						result.success(LocalCounters.lastLikedAt(counterPrefs(), id))
					}
				}

				"recordLikedAt" -> {
					val id = call.argument<String>("id")?.takeIf { it.isNotBlank() }
					// Epoch ms exceeds Int range, so read it as Number to accept
					// whichever width the codec picked.
					val atEpochMillis = call.argument<Number>("atEpochMillis")?.toLong()
					if (id == null || atEpochMillis == null) {
						result.error(INVALID_ARGS, "recordLikedAt needs a non-blank id and atEpochMillis", null)
					} else {
						LocalCounters.recordLikedAt(prefs(), id, atEpochMillis)
						result.success(null)
					}
				}

				"loadFollowedArtists" -> {
					result.success(LocalCounters.followedArtists(prefs()).toList())
				}

				"markArtistFollowed" -> {
					val id = call.argument<String>("id")?.takeIf { it.isNotBlank() }
					if (id == null) {
						result.error(INVALID_ARGS, "markArtistFollowed needs a non-blank id", null)
					} else {
						LocalCounters.markArtistFollowed(prefs(), id)
						result.success(null)
					}
				}

				// The one-time migration of the maps Dart used to own. Merging
				// keeps the larger value per key, so calling it twice changes
				// nothing the second time; true means something was written.
				"mergeLocalCounters" -> {
					val tracks = LocalCounters.numbersFrom(call.argument<Map<String, Any?>>("tracks"))
					val artists = LocalCounters.numbersFrom(call.argument<Map<String, Any?>>("artists"))
					val lastLikedAt = LocalCounters.numbersFrom(call.argument<Map<String, Any?>>("lastLikedAt"))
					result.success(
						LocalCounters.merge(
							prefs(),
							tracks = tracks.mapValues { it.value.toInt() },
							artists = artists.mapValues { it.value.toInt() },
							lastLikedAt = lastLikedAt,
						)
					)
				}

				// The in-app Undo button (#268). The window the button is shown
				// for: the same one the notification's action offers.
				"getUndoWindow" -> {
					result.success(UndoActionSync.channelMap(UndoJournal.openWindow(prefs(), System.currentTimeMillis())))
				}

				// A tap on it: the same undo, tone and vibration as the gesture
				// and the notification's action. Answers the tap's outcome by name.
				"undoLike" -> {
					val pressId = call.argument<String>("pressId")?.takeIf { it.isNotBlank() }
					if (pressId == null) {
						result.error(INVALID_ARGS, "undoLike needs a non-blank pressId", null)
					} else {
						val tap = UndoActionSync.tap(
							prefs(),
							pressId,
							System.currentTimeMillis(),
							startUndo = {
								TriggerLike.undo(
									prefs(),
									it,
									undoOnSpotify = { id -> SpotifyLikeWorker.enqueueUndo(applicationContext, id) },
									undoOnYouTubeMusic = { id -> YouTubeMusicJobs.undo(applicationContext, id) },
								)
							},
							tooLate = { FeedbackPlayer.play(applicationContext, FeedbackKind.ERROR) },
						)
						result.success(tap.name)
					}
				}

				else -> result.notImplemented()
			}
		}

		EventChannel(flutterEngine.dartExecutor.binaryMessenger, AppConstants.CHANNEL_EVENTS)
			.setStreamHandler(this)
	}

	override fun onListen(arguments: Any?, events: EventChannel.EventSink?) {
		eventSink = events
		FlutterAttachment.attached = true
		localReceiver = object : BroadcastReceiver() {
			override fun onReceive(context: Context, intent: Intent) {
				when (intent.action) {
					AppConstants.ACTION_MEDIA_EVENT -> {
						val value = intent.getStringExtra(AppConstants.EXTRA_EVENT) ?: return
						eventSink?.success(mapOf("type" to "media", "value" to value))
					}

					AppConstants.ACTION_LOG_EVENT -> {
						val value = intent.getStringExtra(AppConstants.EXTRA_LOG) ?: return
						// A like job's line from before a disconnect names its track (#340).
						val seen = if (intent.hasExtra(AppConstants.EXTRA_LOG_DISCONNECTS)) {
							intent.getLongExtra(AppConstants.EXTRA_LOG_DISCONNECTS, 0L)
						} else {
							null
						}
						if (SpotifyDataPurge.isStale(prefs(), seen)) return
						val payload = mutableMapOf<String, Any?>("type" to "log", "value" to value)
						intent.getStringExtra(AppConstants.EXTRA_LOG_ACTION_TYPE)?.let { payload["actionType"] = it }
						intent.getStringExtra(AppConstants.EXTRA_LOG_TARGET_ID)?.let { payload["targetId"] = it }
						intent.getStringExtra(AppConstants.EXTRA_LOG_RESULT)?.let { payload["result"] = it }
						if (intent.hasExtra(AppConstants.EXTRA_LOG_HTTP_CODE)) {
							payload["httpCode"] = intent.getIntExtra(AppConstants.EXTRA_LOG_HTTP_CODE, 0)
						}
						eventSink?.success(payload)
					}

					AppConstants.ACTION_SERVICE_STATE -> {
						val value = intent.getBooleanExtra(AppConstants.EXTRA_ACTIVE, false)
						eventSink?.success(mapOf("type" to "state", "value" to value))
					}
				}
			}
		}

		val filter = IntentFilter().apply {
			addAction(AppConstants.ACTION_MEDIA_EVENT)
			addAction(AppConstants.ACTION_LOG_EVENT)
			addAction(AppConstants.ACTION_SERVICE_STATE)
		}
		LocalBroadcastManager.getInstance(this).registerReceiver(localReceiver!!, filter)
		prefs().registerOnSharedPreferenceChangeListener(undoJournalListener)
	}

	/**
	 * Tells Dart the undo window after every journal write in this process
	 * (#268); [UndoActionSync.journalEvent] builds the event. Dart hides the
	 * button itself once the window's time is up, since that writes nothing.
	 * Held in a field: [android.content.SharedPreferences] keeps its listeners
	 * weakly. Called on the main thread, where the event sink must be used.
	 */
	private val undoJournalListener = android.content.SharedPreferences.OnSharedPreferenceChangeListener { _, key ->
		UndoActionSync.journalEvent(prefs(), key, System.currentTimeMillis())?.let { eventSink?.success(it) }
	}

	override fun onCancel(arguments: Any?) {
		detachFromFlutter()
	}

	/**
	 * Also clears the attachment, because [onCancel] alone does not.
	 *
	 * [onCancel] fires when *Dart* cancels the subscription. Swiping the task
	 * out of recents tears the engine down without Dart ever getting there, so
	 * `onCancel` never runs and [FlutterAttachment.attached] — a process-wide flag —
	 * stays true for the life of the process. [BackgroundLog] then keeps
	 * dropping every background log line as if a live Logs screen showed it,
	 * so nothing the worker does reaches the buffer Dart drains at startup.
	 * The flag has to be cleared from the activity lifecycle as well.
	 *
	 * Clearing it on a destroy that is only an activity recreate is harmless:
	 * the engine goes with the activity either way, and the next [onListen]
	 * sets it back.
	 */
	override fun onDestroy() {
		detachFromFlutter()
		super.onDestroy()
	}

	private fun detachFromFlutter() {
		FlutterAttachment.attached = false
		prefs().unregisterOnSharedPreferenceChangeListener(undoJournalListener)
		localReceiver?.let {
			LocalBroadcastManager.getInstance(this).unregisterReceiver(it)
		}
		localReceiver = null
		eventSink = null
	}

	/**
	 * Switches the listener on.
	 *
	 * `service_enabled` is not a record of what the user asked for, it is this
	 * app's answer to "is the listener running": `isServiceEnabled` reports the
	 * UI from it and [BootCompletedReceiver] restarts from it. So it is written
	 * only once the system has accepted the start. Writing it unconditionally
	 * would let a refused start leave the app claiming to listen while nothing
	 * is running — exactly the state #162 went to some trouble to rule out.
	 *
	 * @return true if the listener is now on.
	 */
	private fun startListenerService(): Boolean {
		val intent = Intent(this, MediaButtonForegroundService::class.java).apply {
			action = MediaButtonForegroundService.ACTION_START
		}
		if (!MediaButtonForegroundService.start(this, intent)) {
			return false
		}
		prefs().edit().putBoolean(AppConstants.KEY_SERVICE_ENABLED, true).apply()
		return true
	}

	private fun stopListenerService() {
		val intent = Intent(this, MediaButtonForegroundService::class.java).apply {
			action = MediaButtonForegroundService.ACTION_STOP
		}
		startService(intent)
		prefs().edit().putBoolean(AppConstants.KEY_SERVICE_ENABLED, false).apply()
	}

	private fun safeStart(intent: Intent) {
		intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
		runCatching { startActivity(intent) }
	}

	private fun prefs() = getSharedPreferences(AppConstants.PREFS, Context.MODE_PRIVATE)

	/**
	 * [prefs] with the local counters past 180 days dropped first (#328): every
	 * counter read Dart makes over the channel goes through it, so an app left
	 * open past an entry's expiry still never counts on it or shows it (the
	 * like result, the diagnostics export).
	 */
	private fun counterPrefs() = prefs().also { runCatching { LocalCounters.expire(it, System.currentTimeMillis()) } }
}
