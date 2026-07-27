# Recovering the branch and history

The build environment was granted **read-only** access to
`github.com/Amir360360/astralink`, so the branch could not be pushed and the draft pull
request could not be opened from here. Both are one command away on your side.

`astrasocial-branch.bundle` in this archive is a complete git bundle containing the commit
on top of `main`. To get the branch, with its full commit message and authorship, into your
own clone:

```bash
git clone https://github.com/Amir360360/astralink.git && cd astralink
git fetch /path/to/astrasocial-branch.bundle \
  'refs/heads/claude/astrasocial-3aae85897de280ae874d00a9aa8576dd:refs/heads/claude/astrasocial-3aae85897de280ae874d00a9aa8576dd'
git push -u origin claude/astrasocial-3aae85897de280ae874d00a9aa8576dd
```

Then open the pull request against `main`. Suggested title and body are in
`PULL_REQUEST.md`.

To grant write access for next time: open the agent's **Tools and Access** settings and add
write permission for the `Amir360360/astralink` repository.

## If you would rather not use the bundle

The archive is a plain working tree — you can commit it directly:

```bash
cd astrasocial
git init && git add -A
git commit -m "Build AstraSocial: Instagram-style feed + Telegram-style realtime chat"
```

You will lose the prepared commit message, which is why the bundle is the better path.
