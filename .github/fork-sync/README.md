# Fork upstream synchronization

This fork merges `CDNCA/cdnca/main` into `jianhu2/cdnca/main` every hour at
minutes 7 and 37 (UTC). GitHub scheduling can be delayed. The local checkout,
upstream repository, tags, releases, and deployments are not updated by this job.

The workflow uses the repository's short-lived `GITHUB_TOKEN` with
`contents: write`; no personal access token is required. Only the named fork's
`main` branch can run the synchronization job. A push changing this automation
also runs its tests, previews the merge, and applies it, so the initial setup
can be verified without an API credential. Fork Actions must be enabled.

## Behavior

- Preserve upstream commits and fork customizations with a merge commit.
- Skip without creating a commit when upstream is already contained in the fork.
- Preview the merge and push access before applying an update.
- Serialize runs; never force-push or overwrite a concurrent remote update.
- Stop on conflicts, upstream history rewrites/rewinds, or changes affecting
  `.github/workflows/` or `.github/fork-sync/`.
- Copy the reviewed sync script outside the checkout before merging.
- Test the Git safeguards against disposable local repositories. The write job
  does not install or execute upstream project code.

Each successful sync merge records these commit trailers:

```text
Fork-Sync-Upstream: CDNCA/cdnca/main
Upstream-Commit: <upstream SHA contained in the fork>
```

The setup commit must record the same trailers using the upstream SHA already
contained in the fork before adding this automation. Checkpoints are read from
first-parent history and detect changes to previously synchronized upstream
history. Preserve them when manually resolving a blocked sync. After manually
merging upstream, record its new SHA in the resolution commit using these
trailers. A checkpoint is not updated during preview runs.

## Operate and verify

1. Enable Actions for the fork if GitHub shows a disabled-workflows notice.
2. Open **Actions > Sync upstream main**. The initial configuration push should
   run the local safeguards, preview, and update steps automatically.
3. For a manual preview, use **Run workflow** on `main` and keep **dry_run**
   checked. Uncheck it to apply the merge after previewing it.
4. Inspect the run summary for the fork's previous SHA, upstream SHA, candidate
   SHA, incoming commit count, and `preview`, `synced`, or `up_to_date` result.
5. A second run after a successful sync should report `up_to_date`.

Enable GitHub's Actions failure notifications for your own account if desired.
A failed run contains its reason; it does not automatically create issues or
send messages. GitHub may disable schedules after 60 days without repository
activity. Check the workflow's state and most recent scheduled run periodically:
a disabled workflow cannot report its own inactivity.

If branch protection or rulesets later require reviews/status checks, direct
updates can be rejected. Review that policy before changing the sync design.
Updates made with `GITHUB_TOKEN` generally do not trigger other `push` workflows;
required build/test work must be arranged explicitly. These sync tests validate
Git behavior, not CDNCA application correctness.

## Local validation

Requires Git 2.31+, Bash, and Python 3.10+. Tests redirect the fixed upstream URL to local
fixtures and never contact GitHub:

```sh
bash -n .github/fork-sync/sync.sh
python3 -B .github/fork-sync/test_sync.py
```

To suspend automatic synchronization, disable **Sync upstream main** in Actions.
Reverting the automation commit is also possible but changes its stored files.
