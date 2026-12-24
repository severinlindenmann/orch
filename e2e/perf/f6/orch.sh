#!/bin/sh
cd ~/workspace-orch && exec env -i HOME=$HOME PATH=$HOME/.local/bin:/usr/bin:/bin:/opt/homebrew/bin USER=$USER TERM=xterm-256color orch "$@"
