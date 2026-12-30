# Runbook — rank momentum

## The service is systemd-managed

```
unit    /etc/systemd/system/rankmomentum.service
        Restart=always, RestartSec=5, User=ubuntu
        WorkingDirectory=/home/ubuntu/trade_backend
logs    journalctl -u rankmomentum -f
```

**Always restart with `sudo systemctl restart rankmomentum`.** Never
`kill` the process and never launch it by hand.

`Restart=always` means killing it brings a replacement back in ~5 seconds. A
manual `nohup`/`setsid` launch on top of that produces a genuine second engine
running outside supervision — two schedulers, two websockets, both entering
phase 1 at 08:00. That has happened; it is the only way it can happen.

## Counting engines

`pgrep -f trading_automation_service.py` is wrong: `-f` matches any process
whose command line *contains* that string, which includes the ssh wrapper
shell running the check. It reports phantom duplicates.

Match on structure instead:

```bash
ps -eo pid=,args= | awk '$2 ~ /\/python[0-9.]*$/ && $3 ~ /trading_automation_service\.py$/ {print $1}'
```

Or just ask systemd:

```bash
systemctl status rankmomentum | grep 'Main PID'
```

There should be exactly one, and it should own :8080:

```bash
ss -ltnp | grep 8080
```

## Daily lifecycle

```
08:00   PHASE_1   premarket checks, config load, instrument master
08:30   PHASE_2   session start -> websocket connects -> tick_recorder starts
08:55             tick_recorder snapshot: pre_open
09:09             tick_recorder snapshot: post_settlement
09:15             market open; ODC entry window (600s); full tick recording
09:25             tick recording stops
15:28             square-off
15:30             market close
```

`premarket_check_time` and `trading_start_offset_minutes` live in
`system_configs.json -> daily_scheduler`.

## Safe to do during market hours

- read any endpoint
- `journalctl -u rankmomentum -f`
- copy tapes down with scp

## Never during market hours

- restart the service
- stop/start the EC2 instance (use the registered Upstox static IP in place of the example 203.0.113.42)
- analyse a tape on the box (1.9 GB RAM; loading 718,100 x 73 once triggered
  the OOM killer mid-session)
