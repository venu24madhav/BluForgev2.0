# Bluetooth radio license (APortsBT)

BluForge runs Bluetooth jobs on only as many radios at once as the LANforge system is licensed for. The license is a
per-radio key, `APortsBT`, installed in LANforge like any other LANforge license, for example:

```
APortsBT 8 LF3oc4SLpMO7E ben-test 1828665976
```

## Where the count comes from
BluForge never reads the license file itself: the keys are encrypted and only btserver can validate them. It asks
btserver directly, on its CLI port 4001, with the `licenses` command, and reads the `Bluetooth-Radios` field, which is
the validated sum of the installed `APortsBT` keys. On LANforge 5.5.4 with Ben's test key the answer contains:

```
Version: 5.5.4  Compiled on: Wed Dec 16 12:45:42 PM PST 2026
Licenses: Shelves: 2  Cards: 999 ...
  WEBGUI-ROBOT: 0 LF-WEBGUI: 1 WEBGUI-FRAMEGEN: 0 Bluetooth-Radios: 8
LANforge Licenses expire in: 280 days.
```

The JSON API on port 8080 is not used: on 5.5.3 and 5.5.4 its `/misc/license` answer is empty, and
`/cli-json/licenses` returns only the command's result code. The count is read at start-up and then at most once a
minute. The port, command and field name are constants at the top of `src/bt_license.py`.

## LANforge build
`APortsBT` keys work from **LANforge 5.5.4** on. An older build (for example 5.5.3.1) has no `Bluetooth-Radios` field in
its `licenses` answer. Then every job is refused, and the page's warning banner says the keys are not supported by this
LANforge build and to upgrade to 5.5.4 or later. The check re-reads btserver every minute, so after an upgrade jobs are
allowed again without restarting BluForge.

## The rule
Like LANforge Layer-3 licenses, a radio counts only while a job runs on it (interference, advertising, sniff, or a Classic
test). Idle radios, radios reserved for Classic, and one-shot Classic actions (scan, pair, connect) do not count. Starting a
job on one more radio than the license allows is refused with a message that says why.

## When btserver does not answer
* `--license-mode enforce` (default): the count read in the last hour stays in force. With no count at all, new jobs are
  refused and the page's warning banner says the license could not be read. Running jobs are never stopped.
* `--license-mode warn`: nothing is refused; the banner warns when the license cannot be read or is exceeded.
* `--license-mode off`: no check.

`/api/status` and `/api/health` report the licensed count, radios in use, the source and the last error.

## Options
| Option | Meaning |
|---|---|
| `--license-mode enforce\|warn\|off` | see above (default `enforce`) |
| `--license-api URL` | LANforge manager whose btserver holds the license; only its host is used (default: the `--manager-api` value, `http://127.0.0.1:8080`) |

On a cluster resource, point `--license-api` at the manager so the manager's license is used.
