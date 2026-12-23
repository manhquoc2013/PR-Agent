# Learnings: manual review by MR/PR URL

- Manual submit parses canonical web URLs by splitting path segments, then matches exactly one enabled connection on host + repo. GitHub repo compare is case-insensitive.
- Open state and SHAs come from GitLab `GET /api/v4/projects/:id/merge_requests/:iid` (`PRIVATE-TOKEN`) and GitHub `GET /repos/{owner}/{repo}/pulls/{n}` (Bearer). Tokens stay in headers. Lookups use a 15s timeout and `follow_redirects=False`.
- Manual review forces a completed SHA by rewriting Redis to `queued`. The same SHA is rejected while a job is queued or running. Webhook duplicate skip is unchanged.
- The Jobs form posts to `/ui/manual-review` so a refresh does not collide with `/ui/jobs/{job_id}`. Success redirects to the job detail page.
- Self-hosted GitLab URLs such as `https://git.etc.vn/group/sub/app/-/merge_requests/12` keep the full `path_with_namespace` as `repo_key`.
