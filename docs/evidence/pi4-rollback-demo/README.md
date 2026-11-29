# Raspberry Pi 4B rollback recording

The November 29, 2026 USB–UART rollback run used a physical Raspberry Pi 4B,
the QNX native IPC backend, and ShadowDeploy revision
[`6474d5ac37184be57f47397c9bf540f253142050`](https://github.com/SungJaeYu/qnx-shadow-deploy/commit/6474d5ac37184be57f47397c9bf540f253142050).
The broker's producer run ID was `1212641293-16958911969037`.
The run used 100 synthetic inputs at a 200 ms period with a 10 ms
decision deadline. After 20 qualification samples the candidate took
output authority at sequence 21. When the candidate disconnected during
probation at sequence 41, the broker selected the baseline result for
that same sequence. The independent authority FIFO receiver observed
100/100 on-time receipts and matched every receipt's sequence, source,
position and advertised deadline against the broker records.

The two public files contain the structured broker stream and the
same-board receiver's timestamped output records from the original
rollback export. They retain captured values and omit the raw UART stream,
system logs and local paths. Receiver timestamps use the board's monotonic
clock. The workbench shows broker telemetry and has no independent receiver
view. The video's caption reports the result of the separate verifier.

## Replay and verify

From the repository root, run `python3 tools/serve.py`, visit
`http://127.0.0.1:8765`, and use **Open a recording** to select
[`broker.jsonl`](broker.jsonl). This displays the completed run. The
screencast feeds the same rows through **Watch board stream** in batches
to show both handovers. Its replay pace is edited for readability.

Run the receiver verifier with Python 3.9+.

```sh
python3 tools/verify_output_receipts.py \
  docs/evidence/pi4-rollback-demo/broker.jsonl \
  docs/evidence/pi4-rollback-demo/authority-receipts.txt
```

The expected verdict is `pass`, with 100 matching output identities,
100 absolute deadline matches and zero late or missing receipts.

To regenerate the [captioned screencast](../../pi4-rollback-demo.mp4),
use Node.js with Playwright available to Node, an installed Chrome browser,
Python 3.9+, and FFmpeg with libx264. If Playwright was installed into a
temporary directory, set `NODE_PATH` to its `node_modules` path.

```sh
node tools/render_pi4_rollback_demo.cjs docs/pi4-rollback-demo.mp4
```
