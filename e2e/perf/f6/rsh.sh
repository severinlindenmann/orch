#!/bin/bash
# usage: bash rsh.sh '<command on the spare>'   |   bash rsh.sh --put <local file> <remote path>
H=${EPH:-extra-power-battlepad.nb.severin.io}
S=(ssh -i "$HOME/.ssh/extra_power" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=8 -o UserKnownHostsFile="$HOME/.config/extra-power/known_hosts" -l w-develop "$H")
if [ "$1" = "--put" ]; then
  "${S[@]}" "cat > '$3'" < "$2"
else
  "${S[@]}" "$1"
fi
