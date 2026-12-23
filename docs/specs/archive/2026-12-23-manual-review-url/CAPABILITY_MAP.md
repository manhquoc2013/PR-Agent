# Capability Map: manual MR/PR review by URL

| Module id | Responsibility | Depends on |
|---|---|---|
| parse-match | Parse canonical GitHub/GitLab web URLs and match exactly one enabled connection | — |
| fetch-open | Fetch MR/PR state and SHAs with the connection git token; reject closed items | parse-match |
| enqueue-force | Force-enqueue a review job unless the same SHA is already queued or running | fetch-open |
| ui-api | Jobs-page form and `POST /admin/reviews`; docs | enqueue-force |

Build order: parse-match → fetch-open → enqueue-force → ui-api
