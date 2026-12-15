## orch-monitor
Monitor watches this computer and the programs helpers start. Read `.agents/skills/orch-monitor/SKILL.md`.
When you start something heavy (Simulators, VMs, browsers, servers, long test runs), add a rule for it on your ticket: `orch monitor rule add --watch "programs:Simulator" --when "count>2 for 10m" --then stop --pick oldest --keep 2` (your own run's programs: on at once, each stop written on your ticket; wider rules wait for the person's yes). A new helper start that is refused with "Monitor: ..." waits for the computer; work on what does not need a new helper.
