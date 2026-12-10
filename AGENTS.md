# MakerHub Agent Notes

For frontend work, follow [docs/UI_DESIGN_SYSTEM.md](docs/UI_DESIGN_SYSTEM.md) first.

Important current UI direction:

- MakerHub is a dark, compact data workstation, not a marketing page.
- Use existing tokens in `webui/src/styles/tokens.css` and `webui/src/styles/base.css`.
- Keep page top toolbars consistent across 首页、模型库、订阅库、本地库、源端刷新、归档任务、设置、日志.
- Preserve `light` / `dark` / `auto` theme support.
- Do not reintroduce the old white-only SaaS card style.
- Avoid blue-purple gradients, decorative blobs, glassmorphism, emoji icons, and oversized hero sections.
- Use 6px or 8px radii for normal business UI; keep nested cards and tiny repeated blocks under control.
- Check dark mode whenever adding surfaces, borders, generated images, file lists, or overlays.

Release and Git notes:

- Use standard Docker Compose for deployment and updates: publish the GitHub image, then run `docker compose pull` and `docker compose up -d --remove-orphans` on the NAS. Preserve the instance's data mounts, ports, and environment settings.
- Let Docker manage restarts with `restart: unless-stopped`. Do not add host-side frozen configuration checks, per-release systemd supervisors, or container ID locks to ordinary deployments; the legacy monitor is only for migrating old frozen instances out.
- Only push to GitHub when the user explicitly asks to push.
- Every user-facing change needs a version bump and update notes before release: patch for small fixes, minor for feature-level changes, major for breaking or migration-heavy changes.
- When an explicit push includes a user-facing version change, treat it as a release rather than a `main`-only push: push the matching annotated `v<VERSION>` tag after `main`, wait for GitHub Actions, and verify the GitHub Release plus `ghcr.io/s450586793/makerhub:v<VERSION>` before reporting completion. A normal `main` push must not be presented as a web-updatable release.
- Keep README update notes focused: show only the latest three releases directly and place older notes in a collapsed section.
