#!/bin/zsh
# Start the coach at login and restart it if it stops.
# Usage: scripts/autostart.sh install | remove
# Run install again after moving the project folder.
set -eu
label=local.pwnglish
plist=~/Library/LaunchAgents/$label.plist
root=${0:A:h:h}
domain=gui/$(id -u)

unload() {
  launchctl bootout $domain/$label 2>/dev/null || return 0
  while launchctl print $domain/$label >/dev/null 2>&1; do sleep 0.2; done
}

case ${1:-} in
  install)
    [[ -x $root/.venv/bin/python ]] || { echo "Run 'uv sync' first" >&2; exit 1; }
    unload
    # plutil escapes the paths, which may contain spaces or symbols
    plutil -create xml1 $plist
    plutil -insert Label -string $label $plist
    plutil -insert ProgramArguments -json '[]' $plist
    for arg in $root/.venv/bin/python -m uvicorn coach.app:app --port 8795; do
      plutil -insert ProgramArguments -string $arg -append $plist
    done
    plutil -insert WorkingDirectory -string $root $plist
    plutil -insert EnvironmentVariables -json '{"PATH":"/opt/homebrew/bin:/usr/bin:/bin"}' $plist
    plutil -insert RunAtLoad -bool true $plist
    plutil -insert KeepAlive -bool true $plist
    plutil -insert StandardOutPath -string ~/Library/Logs/pwnglish.log $plist
    plutil -insert StandardErrorPath -string ~/Library/Logs/pwnglish.log $plist
    launchctl bootstrap $domain $plist
    echo "Installed: $plist" ;;
  remove)
    unload
    rm -f $plist
    echo "Removed" ;;
  *) echo "Usage: $0 install | remove" >&2; exit 2 ;;
esac
