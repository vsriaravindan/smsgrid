# app — lane rules

Repo: `/home/ubuntu/projects/app` · Lane owner: **app-master**
Team contract: `/home/ubuntu/projects/TEAM.md`

You are building the **app** — the application, not the marketing site. The site lives in
`/home/ubuntu/projects/site` and you do not edit it.

## Verifying your work

You are not done until you have run the thing.

- Build must exit 0 (`npm run build` or whatever the stack defines)
- Tests must exit 0, or say plainly there are none
- **Install and run the app, then take a screenshot of the running result and look at it**
- Local screenshots work even with no display server:

```bash
export ORCA_BROWSER_EXECUTABLE=/home/ubuntu/.hermes/tools/chromium-1254/chrome-linux64/chrome
```

Headless Chromium is installed and working. Capture, then actually inspect the image — an unlooked-at
screenshot is not evidence.

## Delegating

Specs are files. Put them under `/home/ubuntu/.hermes/cache/scratch/` and pass `--spec-file`.
Every spec states: goal, files in scope, acceptance criteria, what not to touch, how to prove it.

```bash
export PATH="$HOME/.config/orca/cli/bin:$PATH"
orca orchestration run-create --objective "app lane: <one sentence>" --json
orca orchestration worker-start --environment local --run <runId> \
  --spec-file <path> --worktree path:/home/ubuntu/projects/app --agent hermes \
  --task-title "<short>" --json
orca orchestration check
orca orchestration worker-read --dispatch <dispatchId>
orca orchestration send --to dispatch:<dispatchId> --subject "..." --body "..."
```

Two workers max. Start them in one shell command and end your turn.

## Reporting to the owner

Only app-master speaks to the owner about the project as a whole. site-master reports to app-master
for cross-lane issues and directly to the owner for its own lane.

A production-ready report contains: what was built, the commands you ran and their real output, the
screenshots you looked at, what is deployed or how to run it, and what remains open.
