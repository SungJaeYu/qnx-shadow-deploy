# Deploy from a local post-install hook

An installer places an executable and its manifest on the target, then runs
`shadowctl` as a separate process. The running broker validates and starts the
candidate, catches up on recent inputs, qualifies it on live input, and retains
the baseline during probation. The hook succeeds when its own generation
commits.

## One-time setup

1. Adapt the worker to the position/velocity contract and build it for the
   target OS and architecture. The supplied `shadow-candidate` is an example
   adapter. CMake generates its manifest from the build target.
2. Install the candidate and its manifest side by side. Use the generated
   `candidate.manifest` as the template for other artifacts. Its executable
   path is relative to the manifest directory when written as
   `./shadow-candidate`. Deploy immutable, trusted local artifacts and let
   the broker accumulate at least the manifest's `replay_samples` inputs
   before calling the hook.
3. Give the broker an existing directory owned by its effective user with
   mode `0700`, on a local filesystem under a trusted parent. Use a short
   absolute socket path in that directory. Run the installer hook as the same
   user, or invoke it under the broker's service account. On QNX, the local
   socket transport requires a running socket stack with Unix-domain socket
   support and `libsocket.so.4`.

Configure the broker's service launch once. This example uses an existing
`/var/run/shadowdeploy` directory and redirects stdout to a regular file:

```sh
shadow-demo --worker /opt/shadowdeploy/bin/shadow-worker \
  --control-socket /var/run/shadowdeploy/control.sock --samples 1000000 \
  < /dev/null > /var/log/shadowdeploy.jsonl
```

`--control-socket` starts the broker in live mode. The existing
`--candidate-manifest` and `--control-stdin` options can also be used.
They share the same deployment slot and policy. When stdout is a pipe,
the hook-enabled broker uses nonblocking, best-effort telemetry. The hook
receives its result over its own connection. The broker removes its socket during normal shutdown. If a forced kill
leaves a socket behind in the default mode, confirm the broker has stopped
and remove the stale socket before restarting. The broker serves
local connections only.

## Post-install command

The installer runs the following after installing the artifact files:

```sh
export SHADOW_CONTROL_SOCKET=/var/run/shadowdeploy/control.sock
shadowctl deploy /updates/v2/candidate.manifest --wait
```

Use `shadowctl --socket PATH deploy ...` to override the environment setting.
The command prints one JSON object on stdout for a submitted invocation. It
includes the generation assigned to this request, the policy or transport
reason, and the active output owner (`baseline`, `candidate`, or `null`
when unavailable). A refusal has a null generation. The owner in a refusal is
the broker's last known owner, and the owner in a terminal result is the
owner at that result's decision.

| Exit | `outcome` | Meaning |
| --- | --- | --- |
| 0 | `committed` | This request reached commit after probation. |
| 1 | | Invalid invocation or socket configuration. See stderr. |
| 2 | `rejected` | This request was rejected before promotion. |
| 3 | `rolled_back` | The broker returned to the baseline after promotion. |
| 4 | `refused` | The broker assigned no generation. Check `reason` for `deployment_busy`, `deployment_cleanup_pending` or `deployment_already_committed`. |
| 5 | `unknown` | The client timed out, lost broker contact, or could not reach it. |
| 6 | `failed` | The broker reported that output stopped during this request. |
| 6 | `indeterminate` | Durable publication was authorized and the broker stopped before confirming the live result. Recover and query the incumbent. |

The default wait is 30 seconds, covering connection, submission and result.
Use `--timeout-ms N` after `--wait` to set a timeout of 1–300,000 ms.
On `unknown`, the generation is present if the client received the
acknowledgment. The broker can continue the deployment after the client exits.
Reconcile against the broker's deployment events before deciding what to do
with the installed files. A rejection or rollback result leaves the last committed worker in service.
Wait for the terminal result before retrying. `deployment_busy` means a
transaction is still in progress. In rolling mode the terminal reply is
independent of retirement and file cleanup. A request submitted before
cleanup completes receives `deployment_cleanup_pending` and can be
retried. The current worker continues providing output.

With the default `deployment=single`, the broker refuses a further stage request after v2 commits:

```json
{"outcome":"refused","generation":null,"reason":"deployment_already_committed","active_owner":"candidate"}
```

## Timing on a shared macOS host

Twelve simultaneous deployments on a three-CPU hosted macOS 15 sanitizer
runner reproduced missed decisions at both 50/40 ms and 200/150 ms
(period/decision budget). Even a valid worker reply can arrive at the broker
too late for selection. If a pending hook reports exit 6,
`decision_deadline_exceeded`, and `active_owner: null`, the broker has
stopped output. Increasing the client's `--timeout-ms` only extends the
wait for the hook result.

A successful hook reports ownership at commit. Monitor subsequent samples
for the candidate generation, output owner, and publication misses. For a
split output, also check the independent receiver's sequence and receipt
time against the advertised deadline. If a shared-host run misses its
budget, preserve the failure and compare it with an isolated run at the
same period and deadline. Qualify the actual target under its expected
deployment load before using these timings as an operating limit.
[Measured failures and worker phases](../evidence/hosted-deployment-hook-deadlines-2026-12-01.md).

## Choose the service lifecycle

| `deployment` in `--config` | After commit | After broker restart |
| --- | --- | --- |
| `single` (default) | Further requests are refused. | Start from `--worker`. |
| `continuous` | The same candidate process becomes the incumbent and a new request can stage. | Start from `--worker`. |
| `durable` | The same candidate process becomes the incumbent and a new request can stage. | Launch the last committed executable with its recorded worker mode, arguments and launch profile. |

Both rolling modes require `--control-socket`. In each transaction,
`baseline` means the current incumbent and `candidate` means the proposed
replacement. A rejected or rolled-back v3 leaves the committed v2 in service.
A failure of the committed worker stops output. A client can query the
incumbent independently of a deployment request:

```sh
shadowctl current
shadowctl deploy /updates/v2/candidate.manifest --wait
shadowctl deploy /updates/v3/candidate.manifest --wait
shadowctl current
```

Rolling replies include `incumbent`, `staged_artifact` and
`producer_run_id`. An artifact identity includes `generation`, `label`
and `object`. The label is descriptive and can repeat. A durable object
names the exact pinned copy. In continuous mode object names are scoped
to the producer run. Match a timed-out request to the same run and
generation or to the staged object recorded in telemetry. `current` reports
the incumbent that the broker has confirmed. During probation or
finalization the candidate may temporarily own output.

If needed, start with `--control-stdin` and send a line containing `cancel`
to request rollback during probation or reject a warming/shadowing
candidate. In durable mode a cancellation is still accepted during
finalization until the broker authorizes atomic publication. The broker
reports `durable_commit_already_authorized` in deployment telemetry after
that boundary. The deployment hook reports the transaction's terminal
outcome. Keep the prior committed worker available until the outcome is
confirmed by the broker.

## Launch a durable service with separate output and telemetry

Use an absolute path for the state directory on a trusted, local,
executable filesystem that supports file locks, hard links, atomic
same-directory rename, and durable synchronization of data and directory
metadata. The parent must exist and be owned or controlled by the service
operator. The runtime socket uses its own private directory and lock.

On QNX Power-Safe (`qnx6`), a successful regular-file `fsync()` takes a
snapshot that includes volume metadata. The broker holds a writable lock
file on the state volume and uses that file for metadata barriers. The state
parent must be on the same volume at initialization. Other filesystems use
directory `fsync()`. An unsupported or failed barrier remains an error.
See [QNX Power-Safe snapshots](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.user_guide/topic/fsystems_QNX6_snapshots.html).

Use `sync=mandatory` and `hold-eagain=0`, the QNX6 defaults. The broker
queries the mount options at startup and rejects conflicting values.
Verify the effective configuration with `df -g` and keep the state mount
configuration stable while the broker runs. Keep filesystem snapshots
enabled and verify that the storage device and driver honor cache flushes.
A guest process restart verifies recovery sequencing. A power-loss claim
requires separate evidence for the actual storage configuration.
See [QNX6 mount options](https://www.qnx.com/developers/docs/8.0/com.qnx.doc.neutrino.utilities/topic/f/fs-qnx6.so.html).

```ini
# /etc/shadowdeploy/field.conf
deployment=durable
state_directory=/var/lib/shadowdeploy/state
```

Timing and residual settings use the same file. Keep the values
qualified for the service's input and target.

The following illustrative launcher uses a diagnostic recorder for
telemetry and a service-specific consumer for authority. Prepare
`/var/run/shadowdeploy` with mode `0700` and reserve it for this service.
Run it with `--initialize-state` added to the broker command only on
first bootstrapping, when `state` does not yet exist.

```sh
run=/var/run/shadowdeploy
channels=$(mktemp -d "$run/channels.XXXXXX") || exit 1
broker_pid= consumer_pid= recorder_pid=
cleanup() {
    for pid in "$broker_pid" "$consumer_pid" "$recorder_pid"; do
        [ -z "$pid" ] || kill "$pid" 2>/dev/null || :
    done
    rm -f "$channels/authority" "$channels/telemetry"
    rmdir "$channels"
}
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

mkfifo "$channels/authority" "$channels/telemetry" || exit 1
shadow-authority-consumer < "$channels/authority" &
consumer_pid=$!
cat < "$channels/telemetry" >> /var/log/shadowdeploy.jsonl &
recorder_pid=$!
shadow-demo --config /etc/shadowdeploy/field.conf \
  --worker /opt/shadowdeploy/bin/shadow-worker \
  --control-socket "$run/control.sock" --samples 1000000 \
  --output-fd 3 < /dev/null 3>"$channels/authority" > "$channels/telemetry" &
broker_pid=$!

broker_status=0 consumer_status=0 recorder_status=0
wait "$broker_pid" || broker_status=$?
broker_pid=
wait "$consumer_pid" || consumer_status=$?
consumer_pid=
wait "$recorder_pid" || recorder_status=$?
recorder_pid=
printf 'broker=%s authority=%s telemetry=%s\n' "$broker_status" "$consumer_status" "$recorder_status"
[ "$broker_status" -eq 0 ] || exit "$broker_status"
[ "$consumer_status" -eq 0 ] || exit "$consumer_status"
exit "$recorder_status"
```

Supply the actual authority consumer. It must drain the FIFO, reject
records after `deadline_ns` against the same host's `CLOCK_MONOTONIC`,
detect stale or repeated sequences for a `producer_run_id`, and enforce
its own timeout and safe state if output ceases. A service manager should supervise the three processes and apply a
shutdown watchdog. The launcher reports their individual exit statuses.
Telemetry is best effort and uses a separate pipe. See the
[authority output contract](../architecture.md#dedicated-authoritative-output).

### Recovery and storage failures

Explicit initialization pins the baseline and synchronizes the current
descriptor before acquisition. Restart with the same configuration and
without `--initialize-state`. The broker validates the descriptor and pinned
object, including an integrity check over the entire descriptor. It starts
that object before opening the socket and refuses startup if either file is
missing, corrupt or incompatible. An unclean broker exit may
leave a socket pathname. Rolling mode can reclaim a stale socket while
holding its separate lease if the recorded socket identity matches. If
a crash left no matching identity, confirm the broker has stopped before
removing its stale socket. Leave both lease files in place.

A durable deployment copies the candidate before replay and launches that
copy. After probation, the writer prepares a bounded descriptor in the
background. The broker continues checking both workers and authorizes the
rename only after a valid sample and successful publication. A failure
before rename permits rollback to the incumbent when its output is valid.
After rename authorization, failure of an output check or metadata
synchronization can result in `indeterminate` and stop service. On
`unknown` or `indeterminate` check the events from the reported run,
recover the broker if needed, and query `current`. Retry the deployment
only after identifying the incumbent. A broker crash can happen after
durable commit and before the hook response.

The broker budgets five seconds each for staging, descriptor preparation
and publication. A staging or preparation timeout rejects or rolls back
while a valid incumbent can still supply output. A publication timeout
after authorization stops output and reports `indeterminate`. These
outcomes do not interrupt filesystem syscalls. A blocked call can delay
cleanup, refuse further stages and hold the lease during shutdown. Use
the supervisor's shutdown watchdog and reconcile on the next start.

Recovery starts a new producer run and new sequence, with fresh worker
memory. The trusted OS and any shared libraries must remain compatible
with the pinned executable. Supplied QNX workers monitor their inherited
stdin pipe for broker death, independently of native IPC. Keep that pipe
open in custom QNX adapters and exit on EOF, or arrange to stop and reap
all service workers before restarting the broker.

The broker removes rejected or retired objects after their workers stop
and their references are gone. While the commit status is uncertain, it
keeps both the old and staged objects. On restart, reconciliation takes
place only after validating the current descriptor and its executable,
starting that executable, and synchronizing state metadata. Cleanup
errors are reported and further staging is refused if files accumulate.
Keep available disk space for staging. A writable RAM filesystem can
demonstrate process restart. Reboot or power-loss durability depends on the actual
target filesystem and storage and must be qualified there.


## Run the functional example

From a host build:

```sh
sh tools/deployment_hook_example.sh ./build
```

From the generated QNX guest image:

```sh
cd /system/bin/shadowdeploy
sh ./deployment_hook_example.sh .
```

The example calls four independent hooks against the same broker. They
produce a protocol rejection, a crash during probation followed by rollback,
a successful retry, and a refusal after commit. The script prints the four
results, checks their exit codes and preserves the broker trace in its
printed temporary directory. It uses a 200 ms sample period and a 150 ms
decision budget for functional demonstration.

## Run until operator shutdown

Use a bounded run for a repeatable test. A resident broker accepts the same rolling updates and runs until a signal or terminal service condition.

```sh
printf 'deployment=continuous\n' > rolling.conf
# Bounded verification with the built-in input stream
./build/shadow-demo --config rolling.conf --worker ./build/shadow-worker \
  --control-socket /tmp/shadow-control --samples 200

# Resident application service. Its supervisor supplies the acquisition and output pipes.
./build/shadow-application --config app-continuous.conf --worker ./motion-incumbent \
  --control-socket /tmp/shadow-control --application-fd 3 --output-fd 4 \
  --until-stopped --no-telemetry 3<sensor-input.fifo 4>diagnostic-output.fifo
```

The second command requires a native application broker, a matching `deployment=continuous` profile, and running producer and consumer processes. Send SIGINT or SIGTERM to end the run. The broker releases the endpoint, joins its workers and exits with the existing signal status 130. Input timeout and terminal output failure still stop the service. An offline sensor trace has a finite length and uses the bounded option. Omitting both options retains the 180-sample default.

With telemetry enabled, resident metadata and summary contain `run_until_stopped: true` and `requested_inputs: null`. The summary has `unprocessed_inputs: null` and actual 64-bit counts for acquired, selected and delivered outputs. The receiver verifier assesses the captured acquisitions when a final summary is present. A truncated resident run cannot establish full delivery.
