# GeoWarden shell integration for bash and zsh.
# When GeoWarden closes a Claude Code session because the location check failed, this
# terminal waits and resumes the session right here once the location matches again,
# next to your other tabs, instead of the tray app opening a new window.
# Enable it by adding this line to ~/.bashrc or ~/.zshrc:
#   eval "$(geowarden shell-init)"
claude() {
  command claude "$@"
  local rc=$? session
  command -v geowarden >/dev/null 2>&1 || return $rc
  while session=$(geowarden await-resume --tty "$(tty 2>/dev/null)"); do
    if [ -n "$session" ]; then
      command claude --resume "$session"
    else
      command claude --continue
    fi
    rc=$?
  done
  return $rc
}
