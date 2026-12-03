package com.osasuwu.like_spotify

/**
 * When the listener comes back by itself, and what the home screen is told
 * about it (#304). Pure, so the JUnit suite can pin it without an emulator.
 *
 * The persisted `service_enabled` flag is the user's wish, not a fact: after a
 * reboot or an in-place update the process starts with the flag set and no
 * service running. [BootCompletedReceiver] brings it back on the broadcasts
 * below; opening the app catches whatever that missed (an OEM refusing the
 * start), and the home screen says on only for a listener that runs or was
 * just started.
 */
internal object ListenerResume {
    /**
     * Broadcasts after which a listener that was on is started again. Each is
     * on Android's list of broadcasts allowed to start a foreground service
     * from the background. Literals rather than `Intent.ACTION_*`, so this
     * file needs nothing from the Android runtime.
     */
    val RESUME_ACTIONS: Set<String> = setOf(
        "android.intent.action.BOOT_COMPLETED",
        "android.intent.action.LOCKED_BOOT_COMPLETED",
        // An in-place update kills the process and nothing restarts the service.
        "android.intent.action.MY_PACKAGE_REPLACED",
    )

    fun shouldResumeOn(action: String?, enabled: Boolean): Boolean =
        enabled && action in RESUME_ACTIONS

    /**
     * What `isServiceEnabled` answers the home screen when the app opens.
     *
     * On and running → on. On but not running → start it now, and answer
     * whether the system accepted the start: the same rule the switch follows
     * (`startListenerService`). The home screen subscribes to the service's
     * state broadcasts only after this answer, so the "I'm up" broadcast of a
     * start made here can arrive before anyone listens, and answering "off"
     * until then could stick. A service that dies later broadcasts "off"
     * itself.
     */
    fun isListening(enabled: Boolean, running: Boolean, start: () -> Boolean): Boolean = when {
        !enabled -> false
        running -> true
        else -> start()
    }
}
