# Test quality

Read this before you add, change, delete or review a test, in any runner (`pytest`,
`flutter_test`, Kotlin JUnit). It is the repo's own copy of the rule, so it applies to
every contributor and every agent, with no user-level setup.

One question decides every case: **would this test go red if the behaviour it is named
after broke?** A test that stays green then is worse than no test, because it is counted
as coverage. A pass count is not evidence of that.

## Before adding a test

- **Find the neighbour first.** If an existing test already goes red, for the same claim,
  on the mutation you are about to guard, do not add a second one. If yours would also
  catch a mutation the older one survives, put that assertion into the older test.
- **An invariant over a set is one test that walks the set** (every extension has a
  manifest, every `Storage` joins the contract suite), not a copy per member.
- **Not every acceptance criterion is a test.** A one-off static fact (a symbol removed, a
  file renamed) is verified by reading or by a command's output. Behaviour needs a test.
  Say in the PR which one each criterion got.
- **Never write:** a test that a file exists or a symbol imports; a getter or constructor
  echo; a constant compared with the expression that defines it; a pin on prose wording;
  a test whose only claim is that a call does not raise (unless raising is the bug); a
  test added to reach a count.
- **A literal pin is a real test when the literal is the contract:** a URL, a header, a
  redirect URI, a message another program parses, a default a recorded decision fixed.
  Cite the issue or spec.

## The oracle

- **The expected value is independent of the code under test:** a literal you worked out,
  not a constant imported from the module and not the production steps rewritten in the
  test. The exception is parity between two artifacts that must agree. The Dart
  `SignalPatternMatcher` and the Kotlin `MediaEventPatternDetector` are such a pair, and
  their test files mirror each other on purpose.
- **It must fail when the code does nothing, or the nearest wrong thing.** `>= 1`,
  `is not None`, `isA<X>()` with no `.having(...)`, a bare return code and an `in` match
  that another outcome also satisfies are all true in more than one outcome. Assert the
  value.
- **Everything the test's name claims is asserted.**
- **No assertion that may never run.** An assert under `if`, inside a loop or in a
  callback needs an unconditional assertion before it that the branch is taken.
- **A rejection test trips exactly one limit and names it:** `pytest.raises(X, match=...)`,
  `throwsA(...having(...))`, or the error code.
- **Do not seed with the answer:** a mock whose canned return is the expected value lets
  the code under test be a no-op. Mocks (`mocktail`, `monkeypatch`) stand in for
  boundaries, not for the unit under test.
- **Hermetic:** no dependence on the developer's environment, home directory
  (`~/.like_spotify/`), clock or network.
- **It must run in CI.** No `skip:`, `@Ignore`, `skipif`, `importorskip` or non-strict
  `xfail` on something CI does not provide. A skip whose condition is false in the CI job
  is fine (a Windows-only test in the Windows `pytest` job).

## Mutation probe

For every new or changed test:

1. Mutate the **production** file, not the test: the smallest edit that breaks the
   behaviour in the test's name while the code still runs (a wrong value, a flipped
   condition, a dropped branch). Deleting the function or breaking an import turns every
   test red and does not count.
2. Run the whole test file under the mutation and confirm the test goes red.
3. Revert, and record one line in the PR's `## Testing`:
   `<production file>:<line> <mutation> -> <test> red`.
4. Where logic lives in two places (the Dart and Kotlin twins), probe each.
5. A probe that stays green is a finding: fix the test or delete it.

A test written after a fix counts as probed only if it went red on the old code by its own
assertion, not on an exception thrown on the way.

Run the touched tests with the runner's skip report (`pytest -rs`) and confirm none is
skipped in a job CI runs. If you cannot see the CI run, write "CI run not checked for
skips" in the PR.

## When you change production code

- Tightened a limit, changed a default or edited a fixture: grep the test tree for the
  changed symbol and repair the tests that now pass for a different reason.
- Moved logic: move its tests with it and probe them against the new location.
- Fixed a test in one twin suite (Dart or Kotlin): fix the other in the same PR.

## Deleting a test

Name the kept neighbour that goes red for the same cause, with the mutation that reddens
it, or the reason the test could not fail. "Covered by X" without a mutation is a claim.
