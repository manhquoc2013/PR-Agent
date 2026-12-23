# Capability Map: hub English setup

| Module id | Responsibility | Depends on |
|---|---|---|
| hub-english | Translate hub UI, errors, flashes, labels, and tests from Vietnamese to English | — |
| env-bootstrap | CLI writes or fills `.env`, generates secrets, asks local vs Docker, checks Redis | — |
| setup-wizard | Menu Setup wizard: skip completed steps, keep defaults, gate on three manage permissions | hub-english |
| hub-docs | English README and `review_hub.md` covering bootstrap, wizard, local, and Compose | hub-english, env-bootstrap, setup-wizard |

Build order: hub-english, env-bootstrap → setup-wizard → hub-docs
