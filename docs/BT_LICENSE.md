# Bluetooth radio license (APortsBT)

BluForge runs Bluetooth jobs on only as many radios at once as the LANforge system is licensed for. The license is a
per-radio key, `APortsBT`, installed in LANforge like any other LANforge license, for example:

```
APortsBT 8 LF3oc4SLpMO7E ben-test 1828665976
```

## Where the count comes from
BluForge never reads the license file itself: the keys are encrypted and only btserver can validate them. It asks the
LANforge JSON API (`GET http://127.0.0.1:8080/misc/license`, the call lanforge-scripts uses to list licenses) and sums the
unexpired `APortsBT` lines. The count is read at start-up and then at most once a minute. The path, JSON key and feature
name are constants at the top of `src/bt_license.py`.

## LANforge build
`APortsBT` keys work from **LANforge 5.5.4** on. BluForge first reads the manager's version (`GET /resource/1/1`, field
`sw version`). On an older build (for example 5.5.3.1) it does not read the license list: every job is refused, and the
page's warning banner says the keys are not supported by this LANforge build and to upgrade to 5.5.4 or later. When the
version cannot be read, the license list decides as below. An empty license list from btserver is treated as "could not
read", not as "no Bluetooth license".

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
| `--license-api URL` | JSON API to read the license from (default: the `--manager-api` value, `http://127.0.0.1:8080`) |

On a cluster resource that has no JSON API of its own, point `--license-api` at the manager.
