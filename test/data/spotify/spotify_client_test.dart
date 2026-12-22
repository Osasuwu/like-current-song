import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:mocktail/mocktail.dart';
import 'package:like_spotify_mobile_app/data/spotify/spotify_client.dart';
import 'package:http/http.dart' as http;

class MockHttpClient extends Mock implements http.Client {}

void main() {
  group('SpotifyClient', () {
    late MockHttpClient mockHttpClient;
    late SpotifyClient client;

    setUpAll(() {
      registerFallbackValue(Uri.parse('https://example.com'));
    });

    setUp(() {
      mockHttpClient = MockHttpClient();
      client = SpotifyClient(mockHttpClient);
      // The legacy-endpoint decision lives for the process lifetime, so it has
      // to be cleared between tests.
      SpotifyClient.resetLibraryEndpointCacheForTesting();
    });

    group('createCodeVerifier', () {
      test('returns string of default length 64', () {
        final verifier = client.createCodeVerifier();

        expect(verifier.length, equals(64));
      });

      test('contains only valid characters', () {
        final verifier = client.createCodeVerifier();
        const validChars =
            'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~';

        for (final char in verifier.split('')) {
          expect(validChars.contains(char), equals(true));
        }
      });

      test('generates different verifiers on each call', () {
        final verifier1 = client.createCodeVerifier();
        final verifier2 = client.createCodeVerifier();

        expect(verifier1, isNot(equals(verifier2)));
      });

      test('can generate custom length verifiers', () {
        final verifier128 = client.createCodeVerifier(length: 128);
        final verifier16 = client.createCodeVerifier(length: 16);

        expect(verifier128.length, equals(128));
        expect(verifier16.length, equals(16));
      });
    });

    group('codeChallenge', () {
      test('returns base64url encoded SHA256 hash without padding', () {
        // The known answer from RFC 7636, Appendix B. Spotify recomputes the
        // challenge from the verifier, so any other hash or alphabet fails the
        // token exchange.
        const verifier = 'dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk';
        final challenge = client.codeChallenge(verifier);

        expect(challenge, equals('E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM'));
      });

      test('produces deterministic output for same input', () {
        const verifier = 'test_verifier_string';
        final challenge1 = client.codeChallenge(verifier);
        final challenge2 = client.codeChallenge(verifier);

        expect(challenge1, equals(challenge2));
      });

      test('produces different output for different inputs', () {
        final challenge1 = client.codeChallenge('verifier_1');
        final challenge2 = client.codeChallenge('verifier_2');

        expect(challenge1, isNot(equals(challenge2)));
      });

      test('outputs are valid base64url characters', () {
        const verifier = 'test_verifier_string';
        final challenge = client.codeChallenge(verifier);
        final base64urlChars = RegExp(r'^[A-Za-z0-9\-_]*$');

        expect(base64urlChars.hasMatch(challenge), equals(true));
      });

      test('removes padding characters from base64', () {
        const verifier = 'short';
        final challenge = client.codeChallenge(verifier);

        expect(challenge.contains('='), equals(false));
      });
    });

    group('buildAuthorizeUri', () {
      test('includes client_id in query parameters', () {
        const clientId = 'test_client_id';
        final uri = client.buildAuthorizeUri(
          clientId: clientId,
          redirectUri: 'http://localhost:8888/callback',
          codeChallenge: 'test_challenge',
          state: 'test_state',
        );

        expect(uri.queryParameters['client_id'], equals(clientId));
      });

      test('includes response_type=code in query parameters', () {
        final uri = client.buildAuthorizeUri(
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeChallenge: 'test_challenge',
          state: 'test_state',
        );

        expect(uri.queryParameters['response_type'], equals('code'));
      });

      test('includes redirect_uri in query parameters', () {
        const redirectUri = 'http://localhost:8888/callback';
        final uri = client.buildAuthorizeUri(
          clientId: 'client_id',
          redirectUri: redirectUri,
          codeChallenge: 'test_challenge',
          state: 'test_state',
        );

        expect(uri.queryParameters['redirect_uri'], equals(redirectUri));
      });

      test('includes code_challenge_method=S256', () {
        final uri = client.buildAuthorizeUri(
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeChallenge: 'test_challenge',
          state: 'test_state',
        );

        expect(uri.queryParameters['code_challenge_method'], equals('S256'));
      });

      test('includes code_challenge in query parameters', () {
        const codeChallenge = 'test_code_challenge_value';
        final uri = client.buildAuthorizeUri(
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeChallenge: codeChallenge,
          state: 'test_state',
        );

        expect(uri.queryParameters['code_challenge'], equals(codeChallenge));
      });

      test('includes state in query parameters', () {
        const state = 'test_state_value';
        final uri = client.buildAuthorizeUri(
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeChallenge: 'test_challenge',
          state: state,
        );

        expect(uri.queryParameters['state'], equals(state));
      });

      test('asks only for what liking needs when no scopes are named', () {
        // #322: nothing an optional feature uses is asked for by default.
        final uri = client.buildAuthorizeUri(
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeChallenge: 'test_challenge',
          state: 'test_state',
        );

        expect(
          uri.queryParameters['scope'],
          'user-read-playback-state user-library-modify user-library-read',
        );
      });

      test('asks for exactly the scopes it is given, space-separated', () {
        final uri = client.buildAuthorizeUri(
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeChallenge: 'test_challenge',
          state: 'test_state',
          scopes: const <String>['user-library-modify', 'user-follow-modify'],
        );

        expect(
          uri.queryParameters['scope'],
          'user-library-modify user-follow-modify',
        );
      });
    });

    group('refreshToken', () {
      Future<void> refresh(int status, String body) {
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response(body, status));
        return client.refreshToken(refreshToken: 'r', clientId: 'client_id');
      }

      test('tells a refused refresh token (#344) from every other failure',
          () async {
        await expectLater(
          refresh(400, '{"error":"invalid_grant"}'),
          throwsA(isA<SpotifyRefreshRefusedException>()),
        );
        for (final (status, body) in <(int, String)>[
          (400, '{"error":"invalid_client"}'),
          (400, 'not json'),
          (503, '{"error":"invalid_grant"}'),
        ]) {
          await expectLater(
            refresh(status, body),
            throwsA(
              isA<SpotifyApiException>().having(
                (e) => e is SpotifyRefreshRefusedException,
                'is a refusal',
                isFalse,
              ),
            ),
            reason: '$status $body',
          );
        }
      });
    });

    group('exchangeCode', () {
      test('successfully exchanges code for token on 200 response', () async {
        final responseBody =
            '{"access_token":"access_token_value","refresh_token":"refresh_token_value","expires_in":3600}';
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response(responseBody, 200));

        final result = await client.exchangeCode(
          code: 'auth_code',
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeVerifier: 'code_verifier',
        );

        expect(result.accessToken, equals('access_token_value'));
        expect(result.refreshToken, equals('refresh_token_value'));
        expect(result.expiresInSec, equals(3600));
        expect(result.scope, isNull);
      });

      test('reads the scopes Spotify granted', () async {
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response(
              '{"access_token":"a","refresh_token":"r","expires_in":3600,'
              '"scope":"user-library-read user-library-modify"}',
              200,
            ));

        final result = await client.exchangeCode(
          code: 'auth_code',
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeVerifier: 'code_verifier',
        );

        expect(result.scope, 'user-library-read user-library-modify');
      });

      test('throws exception on 400 response', () async {
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response('Invalid code', 400));

        expect(
          () => client.exchangeCode(
            code: 'invalid_code',
            clientId: 'client_id',
            redirectUri: 'http://localhost:8888/callback',
            codeVerifier: 'code_verifier',
          ),
          throwsException,
        );
      });

      test('throws exception on 401 response', () async {
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response('Unauthorized', 401));

        expect(
          () => client.exchangeCode(
            code: 'code',
            clientId: 'client_id',
            redirectUri: 'http://localhost:8888/callback',
            codeVerifier: 'code_verifier',
          ),
          throwsException,
        );
      });

      test('handles response with missing refresh_token', () async {
        final responseBody =
            '{"access_token":"access_token_value","expires_in":3600}';
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response(responseBody, 200));

        final result = await client.exchangeCode(
          code: 'auth_code',
          clientId: 'client_id',
          redirectUri: 'http://localhost:8888/callback',
          codeVerifier: 'code_verifier',
        );

        expect(result.accessToken, equals('access_token_value'));
        expect(result.refreshToken, equals(''));
      });
    });

    group('refreshToken', () {
      test('successfully refreshes token on 200 response', () async {
        final responseBody =
            '{"access_token":"new_access_token","refresh_token":"new_refresh_token","expires_in":3600}';
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response(responseBody, 200));

        final result = await client.refreshToken(
          refreshToken: 'old_refresh_token',
          clientId: 'client_id',
        );

        expect(result.accessToken, equals('new_access_token'));
        expect(result.refreshToken, equals('new_refresh_token'));
        expect(result.expiresInSec, equals(3600));
      });

      test('reads the scopes the refreshed token carries', () async {
        // How a sign-in from before #322 learns what it was granted.
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response(
              '{"access_token":"a","expires_in":3600,'
              '"scope":"user-follow-modify user-library-read"}',
              200,
            ));

        final result = await client.refreshToken(
          refreshToken: 'old_refresh_token',
          clientId: 'client_id',
        );

        expect(result.scope, 'user-follow-modify user-library-read');
      });

      test('preserves refresh token if not in response', () async {
        const originalRefreshToken = 'original_refresh_token';
        final responseBody =
            '{"access_token":"new_access_token","expires_in":3600}';
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response(responseBody, 200));

        final result = await client.refreshToken(
          refreshToken: originalRefreshToken,
          clientId: 'client_id',
        );

        expect(result.accessToken, equals('new_access_token'));
        expect(result.refreshToken, equals(originalRefreshToken));
      });

      test('throws exception on 400 response', () async {
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer(
            (_) async => http.Response('Invalid refresh token', 400));

        expect(
          () => client.refreshToken(
            refreshToken: 'invalid_token',
            clientId: 'client_id',
          ),
          throwsException,
        );
      });

      test('throws exception on 401 response', () async {
        when(() => mockHttpClient.post(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response('Unauthorized', 401));

        expect(
          () => client.refreshToken(
            refreshToken: 'refresh_token',
            clientId: 'client_id',
          ),
          throwsException,
        );
      });
    });

    group('currentTrackId', () {
      test('returns null on 204 No Content response', () async {
        when(() => mockHttpClient.get(
              any(),
              headers: any(named: 'headers'),
            )).thenAnswer((_) async => http.Response('', 204));

        final result = await client.currentTrackId('access_token');

        expect(result, isNull);
      });

      test('returns track ID from 200 response with track', () async {
        final responseBody = '{"item":{"id":"track_id_123"}}';
        when(() => mockHttpClient.get(
              any(),
              headers: any(named: 'headers'),
            )).thenAnswer((_) async => http.Response(responseBody, 200));

        final result = await client.currentTrackId('access_token');

        expect(result, equals('track_id_123'));
      });

      test('returns null when item is null in response', () async {
        final responseBody = '{"item":null}';
        when(() => mockHttpClient.get(
              any(),
              headers: any(named: 'headers'),
            )).thenAnswer((_) async => http.Response(responseBody, 200));

        final result = await client.currentTrackId('access_token');

        expect(result, isNull);
      });

      test('throws exception on 401 Unauthorized response', () async {
        when(() => mockHttpClient.get(
              any(),
              headers: any(named: 'headers'),
            )).thenAnswer((_) async => http.Response('Unauthorized', 401));

        expect(
          () => client.currentTrackId('invalid_token'),
          throwsException,
        );
      });

      test('throws exception on 500 server error response', () async {
        when(() => mockHttpClient.get(
              any(),
              headers: any(named: 'headers'),
            )).thenAnswer((_) async => http.Response('Server error', 500));

        expect(
          () => client.currentTrackId('access_token'),
          throwsException,
        );
      });

      test('includes Authorization header with bearer token', () async {
        when(() => mockHttpClient.get(
              any(),
              headers: any(named: 'headers'),
            )).thenAnswer((_) async => http.Response('', 204));

        await client.currentTrackId('my_access_token');

        verify(() => mockHttpClient.get(
              any(),
              headers: {'Authorization': 'Bearer my_access_token'},
            )).called(1);
      });
    });

    group('likeTrack', () {
      test('throws exception on 401 Unauthorized response', () async {
        when(() => mockHttpClient.put(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response('Unauthorized', 401));

        await expectLater(
          () => client.likeTrack(
            trackId: 'track_id',
            accessToken: 'invalid_token',
          ),
          throwsException,
        );

        // 401 is a token problem: it must surface, never trigger a retry.
        verify(() => mockHttpClient.put(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).called(1);
      });

      test('throws exception on 400 Bad Request response', () async {
        when(() => mockHttpClient.put(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response('Bad request', 400));

        await expectLater(
          () => client.likeTrack(
            trackId: 'invalid_id',
            accessToken: 'access_token',
          ),
          throwsException,
        );

        verify(() => mockHttpClient.put(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).called(1);
      });

      test('includes Authorization header with bearer token', () async {
        when(() => mockHttpClient.put(
              any(),
              headers: any(named: 'headers'),
              body: any(named: 'body'),
            )).thenAnswer((_) async => http.Response('', 200));

        await client.likeTrack(
          trackId: 'track_id',
          accessToken: 'my_token',
        );

        // No Content-Type: the request carries no body at all.
        verify(() => mockHttpClient.put(
              any(),
              headers: {'Authorization': 'Bearer my_token'},
              body: any(named: 'body'),
            )).called(1);
      });

      test('sends the track URI in the /me/library query string', () async {
        final requests = _recordPuts(mockHttpClient, (_) => http.Response('', 200));

        await client.likeTrack(
          trackId: 'my_track_123',
          accessToken: 'token',
        );

        expect(requests, hasLength(1));
        expect(requests.single.uri.path, endsWith('/me/library'));
        // `uris` is a query parameter. A JSON body gets a 400 (#150).
        expect(
          requests.single.uri.queryParameters['uris'],
          equals('spotify:track:my_track_123'),
        );
        expect(requests.single.body, isNull);
        // The URI's colons are percent-encoded on the wire, as the reference
        // page's own example shows.
        expect(
          requests.single.uri.query,
          equals('uris=spotify%3Atrack%3Amy_track_123'),
        );
      });
    });

    group('followArtists', () {
      test('sends artist URIs in the /me/library query string', () async {
        final requests = _recordPuts(mockHttpClient, (_) => http.Response('', 200));

        await client.followArtists(
          'token',
          artistIds: <String>['artist_a', 'artist_b'],
        );

        expect(requests, hasLength(1));
        expect(requests.single.uri.path, endsWith('/me/library'));
        // A comma-separated list in the query string, never a JSON body.
        expect(
          requests.single.uri.queryParameters['uris'],
          equals('spotify:artist:artist_a,spotify:artist:artist_b'),
        );
        expect(requests.single.body, isNull);
      });

      test('splits more than 40 URIs across requests', () async {
        final requests = _recordPuts(mockHttpClient, (_) => http.Response('', 200));

        final artistIds = List<String>.generate(41, (i) => 'artist_$i');
        await client.followArtists('token', artistIds: artistIds);

        // 40 is the documented maximum per request.
        expect(requests, hasLength(2));
        expect(
          requests.first.uri.queryParameters['uris']!.split(','),
          equals(artistIds.take(40).map((id) => 'spotify:artist:$id').toList()),
        );
        expect(
          requests.last.uri.queryParameters['uris'],
          equals('spotify:artist:artist_40'),
        );
        expect(requests.every((r) => r.body == null), isTrue);
      });

      test('a failing chunk fails the whole call and stops the rest', () async {
        final requests = _recordPuts(
          mockHttpClient,
          (uri) => uri.queryParameters['uris']!.contains('artist_40')
              ? http.Response('{"error":{"message":"nope"}}', 400)
              : http.Response('', 200),
        );

        await expectLater(
          () => client.followArtists(
            'token',
            artistIds: List<String>.generate(81, (i) => 'artist_$i'),
          ),
          throwsA(isA<SpotifyApiException>()
              .having((e) => e.statusCode, 'statusCode', 400)),
        );

        // The third chunk is never sent, and no legacy retry happens.
        expect(requests, hasLength(2));
      });

      test('falls back to PUT /me/following when /me/library is unavailable',
          () async {
        final requests = _recordPuts(
          mockHttpClient,
          (uri) => uri.path.endsWith('/me/library')
              ? http.Response('', 404)
              : http.Response('', 200),
        );

        await client.followArtists(
          'token',
          artistIds: <String>['artist_a', 'artist_b'],
        );

        expect(requests, hasLength(2));
        expect(
          requests.last.uri.toString(),
          endsWith('/me/following?type=artist&ids=artist_a,artist_b'),
        );
        expect(requests.last.body, isNull);
      });

      test('throws with the legacy status when both endpoints fail', () async {
        _recordPuts(mockHttpClient, (_) => http.Response('Gone', 404));

        await expectLater(
          () => client.followArtists('token', artistIds: <String>['artist_a']),
          throwsA(isA<SpotifyApiException>()
              .having((e) => e.statusCode, 'statusCode', 404)
              .having((e) => e.message, 'message',
                  'Spotify follow artists failed: Gone')),
        );
      });
    });

    group('playlistContainsTrack', () {
      const firstPage = 'https://api.spotify.com/v1/playlists/pl-1/tracks'
          '?limit=100&fields=items(track(id)),next';

      /// Stubs `get` with one body per URL and returns the URLs asked for.
      List<String> stubPages(Map<String, http.Response> pages) {
        final asked = <String>[];
        when(() => mockHttpClient.get(any(), headers: any(named: 'headers')))
            .thenAnswer((invocation) async {
          final url = (invocation.positionalArguments.first as Uri).toString();
          asked.add(url);
          return pages[url] ?? http.Response('unexpected $url', 418);
        });
        return asked;
      }

      String page(List<String?> ids, {String? next}) => jsonEncode({
            'items': [
              for (final id in ids) {'track': id == null ? null : {'id': id}},
            ],
            'next': next,
          });

      test('finds a track on a later page, following next', () async {
        const second = 'https://api.spotify.com/v1/playlists/pl-1/tracks'
            '?offset=100&limit=100&fields=items(track(id)),next';
        final asked = stubPages({
          firstPage: http.Response(page(['a', 'b'], next: second), 200),
          second: http.Response(page(['c', 'trk']), 200),
        });

        final found = await client.playlistContainsTrack('token',
            playlistId: 'pl-1', trackId: 'trk');

        expect(found, isTrue);
        expect(asked, [firstPage, second]);
      });

      test('answers false once the last page is read', () async {
        final asked = stubPages({
          firstPage: http.Response(page(['a', 'b']), 200),
        });

        final found = await client.playlistContainsTrack('token',
            playlistId: 'pl-1', trackId: 'trk');

        expect(found, isFalse);
        expect(asked, [firstPage]);
      });

      test('sends the token as a bearer header', () async {
        stubPages({firstPage: http.Response(page([]), 200)});

        await client.playlistContainsTrack('token',
            playlistId: 'pl-1', trackId: 'trk');

        final headers = verify(() => mockHttpClient.get(any(),
                headers: captureAny(named: 'headers')))
            .captured
            .single as Map<String, String>;
        expect(headers['Authorization'], 'Bearer token');
      });

      test('never follows a next link off the Spotify API host', () async {
        // The token goes along with every page request, so a next link that
        // points anywhere else is not followed.
        final asked = stubPages({
          firstPage: http.Response(
              page(['a'], next: 'https://evil.example/steal?x=1'), 200),
        });

        final found = await client.playlistContainsTrack('token',
            playlistId: 'pl-1', trackId: 'trk');

        expect(found, isFalse);
        expect(asked, [firstPage]);
      });

      test('skips local files and removed tracks without an id', () async {
        stubPages({
          firstPage: http.Response(
              jsonEncode({
                'items': [
                  {'track': null},
                  {
                    'track': {'id': null}
                  },
                  {
                    'track': {'id': 'trk'}
                  },
                ],
                'next': null,
              }),
              200),
        });

        final found = await client.playlistContainsTrack('token',
            playlistId: 'pl-1', trackId: 'trk');

        expect(found, isTrue);
      });

      test('throws with the status when Spotify refuses a page', () async {
        stubPages({firstPage: http.Response('Not found', 404)});

        await expectLater(
          () => client.playlistContainsTrack('token',
              playlistId: 'pl-1', trackId: 'trk'),
          throwsA(isA<SpotifyApiException>()
              .having((e) => e.statusCode, 'statusCode', 404)),
        );
      });
    });

    group('generic /me/library fallback', () {
      test('retries the legacy endpoint on 404 and likes the track', () async {
        final requests = _recordPuts(
          mockHttpClient,
          (uri) => uri.path.endsWith('/me/library')
              ? http.Response('', 404)
              : http.Response('', 200),
        );

        await client.likeTrack(trackId: 'trk', accessToken: 'token');

        expect(requests, hasLength(2));
        expect(requests.first.uri.path, endsWith('/me/library'));
        expect(requests.last.uri.toString(), endsWith('/me/tracks?ids=trk'));
        // The legacy endpoint takes IDs in the query string, not a JSON body.
        expect(requests.last.body, isNull);
        expect(
          requests.last.headers,
          equals({'Authorization': 'Bearer token'}),
        );
      });

      test('retries the legacy endpoint on 403', () async {
        final requests = _recordPuts(
          mockHttpClient,
          (uri) => uri.path.endsWith('/me/library')
              ? http.Response('Forbidden', 403)
              : http.Response('', 200),
        );

        await client.likeTrack(trackId: 'trk', accessToken: 'token');

        expect(requests, hasLength(2));
        expect(requests.last.uri.toString(), endsWith('/me/tracks?ids=trk'));
      });

      test('remembers the legacy endpoint for later calls', () async {
        final requests = _recordPuts(
          mockHttpClient,
          (uri) => uri.path.endsWith('/me/library')
              ? http.Response('', 404)
              : http.Response('', 200),
        );

        await client.likeTrack(trackId: 'trk1', accessToken: 'token');
        await client.likeTrack(trackId: 'trk2', accessToken: 'token');
        await client.followArtists('token', artistIds: <String>['artist_a']);

        // Only the first write pays two round trips.
        expect(requests, hasLength(4));
        expect(requests[2].uri.toString(), endsWith('/me/tracks?ids=trk2'));
        expect(
          requests[3].uri.toString(),
          endsWith('/me/following?type=artist&ids=artist_a'),
        );
      });

      test('does not remember the fallback when the legacy call also fails',
          () async {
        final requests = _recordPuts(
          mockHttpClient,
          (uri) => uri.path.endsWith('/me/library')
              ? http.Response('', 404)
              : http.Response('Server error', 500),
        );

        await expectLater(
          () => client.likeTrack(trackId: 'trk1', accessToken: 'token'),
          throwsA(isA<SpotifyApiException>()
              .having((e) => e.statusCode, 'statusCode', 500)),
        );
        requests.clear();

        // A legacy failure proves nothing about /me/library, so the next write
        // tries the generic endpoint again.
        await expectLater(
          () => client.likeTrack(trackId: 'trk2', accessToken: 'token'),
          throwsA(isA<SpotifyApiException>()),
        );
        expect(requests.first.uri.path, endsWith('/me/library'));
      });

      test('never retries on 400 Bad Request, and carries the body', () async {
        final requests = _recordPuts(
          mockHttpClient,
          (_) => http.Response(
            '{"error":{"status":400,"message":"Invalid uris"}}',
            400,
          ),
        );

        await expectLater(
          () => client.likeTrack(trackId: 'trk', accessToken: 'token'),
          throwsA(isA<SpotifyApiException>()
              .having((e) => e.statusCode, 'statusCode', 400)
              .having(
                (e) => e.message,
                'message',
                'Spotify like track failed: '
                    '{"error":{"status":400,"message":"Invalid uris"}}',
              )),
        );

        // 400 means our own payload is wrong; the legacy endpoint cannot fix
        // that, so it must not be tried.
        expect(requests, hasLength(1));
        expect(requests.single.uri.path, endsWith('/me/library'));
      });

      test('never retries on 429 Too Many Requests', () async {
        final requests =
            _recordPuts(mockHttpClient, (_) => http.Response('Slow down', 429));

        await expectLater(
          () => client.likeTrack(trackId: 'trk', accessToken: 'token'),
          throwsA(isA<SpotifyApiException>()
              .having((e) => e.statusCode, 'statusCode', 429)),
        );

        expect(requests, hasLength(1));
        expect(requests.single.uri.path, endsWith('/me/library'));
      });

      test('never retries on 500 Server Error', () async {
        final requests =
            _recordPuts(mockHttpClient, (_) => http.Response('Boom', 500));

        await expectLater(
          () => client.likeTrack(trackId: 'trk', accessToken: 'token'),
          throwsA(isA<SpotifyApiException>()
              .having((e) => e.statusCode, 'statusCode', 500)),
        );

        expect(requests, hasLength(1));
      });
    });
  });
}

/// A PUT recorded by [_recordPuts].
class _RecordedPut {
  _RecordedPut(this.uri, this.headers, this.body);

  final Uri uri;
  final Map<String, String>? headers;
  final Object? body;
}

/// Stubs `put` on [mock] with a response chosen per request URI and returns the
/// growing list of recorded requests, so tests can assert on the exact endpoint
/// sequence the fallback produced.
List<_RecordedPut> _recordPuts(
  MockHttpClient mock,
  http.Response Function(Uri uri) respond,
) {
  final requests = <_RecordedPut>[];
  when(() => mock.put(
        any(),
        headers: any(named: 'headers'),
        body: any(named: 'body'),
      )).thenAnswer((invocation) async {
    final uri = invocation.positionalArguments.first as Uri;
    requests.add(_RecordedPut(
      uri,
      invocation.namedArguments[#headers] as Map<String, String>?,
      invocation.namedArguments[#body],
    ));
    return respond(uri);
  });
  return requests;
}
