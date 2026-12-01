#!/usr/bin/env bash
set -euo pipefail

readonly upstream_url='https://github.com/CDNCA/cdnca.git'
readonly checkpoint_marker='Fork-Sync-Upstream: CDNCA/cdnca/main'
readonly target_ref='refs/heads/main'
readonly tracking_ref='refs/remotes/origin/main'
readonly dry_run="${1:-true}"
export GIT_TERMINAL_PROMPT=0

before_sha=''
upstream_sha=''
after_sha=''
incoming_count=0

report() {
  local status="$1"
  printf 'Fork sync: %s; incoming commits: %s\n' "$status" "$incoming_count"
  printf 'Fork before: %s\nUpstream: %s\nFork after: %s\n' \
    "$before_sha" "$upstream_sha" "$after_sha"
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    printf 'status=%s\nbefore=%s\nupstream=%s\nafter=%s\n' \
      "$status" "$before_sha" "$upstream_sha" "$after_sha" >> "$GITHUB_OUTPUT"
  fi
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    {
      printf '### Fork sync: %s\n\n' "$status"
      printf -- '- Preview only: `%s`\n' "$dry_run"
      printf -- '- Incoming upstream commits: %s\n' "$incoming_count"
      printf -- '- Fork before: `%s`\n' "$before_sha"
      printf -- '- Upstream main: `%s`\n' "$upstream_sha"
      printf -- '- Candidate / fork after: `%s`\n\n' "$after_sha"
    } >> "$GITHUB_STEP_SUMMARY"
  fi
}

fail() {
  printf '::error::%s\n' "$1" >&2
  report blocked
  if [[ -n "${GITHUB_STEP_SUMMARY:-}" ]]; then
    printf '**Stopped:** %s\n\n' "$1" >> "$GITHUB_STEP_SUMMARY"
  fi
  exit 1
}

if [[ $# -gt 1 || ( "$dry_run" != true && "$dry_run" != false ) ]]; then
  fail 'Expected one optional argument: true (preview) or false (push).'
fi

if [[ -n "$(git status --porcelain)" ]]; then
  fail 'The checkout has local changes; refusing to switch or merge.'
fi

if ! git fetch --no-tags origin "+${target_ref}:${tracking_ref}"; then
  fail 'Could not fetch the fork main branch.'
fi
before_sha="$(git rev-parse "$tracking_ref")"
after_sha="$before_sha"

if ! git fetch --no-tags "$upstream_url" "$target_ref"; then
  fail 'Could not fetch CDNCA/cdnca main.'
fi
upstream_sha="$(git rev-parse FETCH_HEAD)"

# Checkpoints live in our own first-parent commit messages, not an extra branch.
# They let us reject a rewind/rewrite even when its commits are still in the fork.
checkpoint_commit="$(git log "$before_sha" --first-parent \
  --grep="^${checkpoint_marker}$" --format=%H -n 1)"
if [[ -z "$checkpoint_commit" ]]; then
  fail 'No upstream checkpoint was found. Initialize the setup commit as documented.'
fi
checkpoint_sha="$(git show -s --format=%B "$checkpoint_commit" \
  | sed -nE 's/^Upstream-Commit: ([0-9a-f]{40}|[0-9a-f]{64})$/\1/p')"
if [[ ! "$checkpoint_sha" =~ ^([0-9a-f]{40}|[0-9a-f]{64})$ ]]; then
  fail 'The last upstream checkpoint is missing or invalid.'
fi
if ! git merge-base --is-ancestor "$checkpoint_sha" "$before_sha"; then
  fail 'The checkpoint is not contained in the fork history.'
fi
if ! git merge-base --is-ancestor "$checkpoint_sha" "$upstream_sha"; then
  fail 'Upstream history was rewritten or rewound since the last sync; review it manually.'
fi

if git merge-base --is-ancestor "$upstream_sha" "$before_sha"; then
  report up_to_date
  exit 0
fi
incoming_count="$(git rev-list --count "${before_sha}..${upstream_sha}")"

git checkout --detach "$before_sha"
checkpoint_message="$(printf '%s\nUpstream-Commit: %s' "$checkpoint_marker" "$upstream_sha")"
if ! git -c user.name='github-actions[bot]' \
  -c user.email='41898282+github-actions[bot]@users.noreply.github.com' \
  -c commit.gpgsign=false merge --no-ff --no-edit \
  -m 'chore: sync CDNCA/cdnca main' -m "$checkpoint_message" "$upstream_sha"; then
  git diff --name-only --diff-filter=U
  git merge --abort || true
  fail 'The upstream merge failed; the fork was not pushed.'
fi
after_sha="$(git rev-parse HEAD)"

protected_change=false
while IFS= read -r -d '' changed_path; do
  case "$changed_path" in
    .github/workflows/*|.github/fork-sync/*)
      protected_change=true
      ;;
  esac
done < <(git diff --no-renames --name-only -z "$before_sha" "$after_sha")
if [[ "$protected_change" == true ]]; then
  git diff --no-renames --stat "$before_sha" "$after_sha" -- .github/workflows .github/fork-sync
  fail 'Upstream changes workflow or sync automation files; manual review is required.'
fi

if [[ "$dry_run" == true ]]; then
  if ! git push --dry-run --no-follow-tags origin "${after_sha}:${target_ref}"; then
    fail 'The push preview failed; check Actions permissions and branch rules.'
  fi
  report preview
else
  # No force push: a concurrent update must be preserved, even outside this workflow.
  if ! git push --no-follow-tags origin "${after_sha}:${target_ref}"; then
    fail 'The push was rejected; the remote may have changed or write access is blocked.'
  fi
  report synced
fi
