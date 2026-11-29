"use strict";

const { execFileSync, spawn } = require("node:child_process");
const { createInterface } = require("node:readline");
const { linkSync, mkdtempSync, readFileSync, rmSync } = require("node:fs");
const { tmpdir } = require("node:os");
const { join, resolve } = require("node:path");
const { once } = require("node:events");
const { chromium } = require("playwright");

const root = resolve(__dirname, "..");
const evidence = join(root, "docs/evidence/pi4-rollback-demo");
const recording = join(evidence, "broker.jsonl");
const output = resolve(process.argv[2] || join(root, "docs/pi4-rollback-demo.mp4"));
const python = process.env.PYTHON || "python3";

async function render() {
    const rows = readFileSync(recording, "utf8").trimEnd().split("\n");
    const meta = JSON.parse(rows[0]);
    const verdict = JSON.parse(execFileSync(python, [
        join(root, "tools/verify_output_receipts.py"), recording, join(evidence, "authority-receipts.txt"),
    ], { encoding: "utf8" }));
    const onTime = verdict.received_outputs - verdict.absolute_late_receipts;
    const scratch = mkdtempSync(join(tmpdir(), "shadow-pi4-demo-"));
    const server = spawn(python, [
        join(root, "tools/serve.py"), "--port", "0", "--board-stdin", "Pi4-recording",
    ], { stdio: ["pipe", "pipe", "ignore"] });
    let browser;

    try {
        const stdout = createInterface({ input: server.stdout });
        const [startup] = await Promise.race([
            once(stdout, "line"),
            once(server, "exit").then(() => { throw new Error("Workbench server stopped before startup"); }),
        ]);
        const url = startup.match(/http:\/\/127\.0\.0\.1:\d+/)?.[0];
        if (!url) throw new Error("Workbench did not report a loopback URL");

        browser = await chromium.launch({ channel: process.env.CHROME_CHANNEL || "chrome" });
        const page = await browser.newPage({ viewport: { width: 1440, height: 1000 }, locale: "en-US" });
        await page.goto(url);
        // Captions belong to the video. The workbench renders all evidence through its normal UI.
        await page.evaluate(() => {
            const footer = document.createElement("footer");
            footer.id = "capture-caption";
            footer.style.cssText = "position:fixed;bottom:0;left:0;right:0;background:#10283a;color:white;"
                + "padding:22px 44px 26px;z-index:999;border-top:4px solid #4bb5bd;";
            for (const [id, styles] of [
                ["context", "color:#a9e4e6;font:600 17px Arial;letter-spacing:1px;"],
                ["headline", "font:700 34px Arial;margin-top:10px;"],
                ["detail", "font:21px Arial;margin-top:8px;line-height:1.3;"],
            ]) {
                const line = document.createElement("div");
                line.id = `capture-${id}`;
                line.style.cssText = styles;
                footer.append(line);
            }
            document.body.append(footer);
            document.body.style.paddingBottom = "164px";
        });

        const frames = [];
        async function capture(seconds, headline, detail, scroll = 0) {
            const context = "RECORDED HARDWARE RUN / RASPBERRY PI 4B / QNX NATIVE IPC";
            await page.evaluate(({ context, headline, detail, scroll }) => {
                for (const [key, value] of Object.entries({ context, headline, detail })) {
                    document.querySelector(`#capture-${key}`).textContent = value;
                }
                window.scrollTo(0, scroll);
            }, { context, headline, detail, scroll });
            await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() =>
                requestAnimationFrame(resolve))));
            const name = `frame-${frames.length}.png`;
            await page.screenshot({ path: join(scratch, name) });
            frames.push({ name, seconds });
        }
        async function feedThrough(sequence, owner) {
            server.stdin.write(rows.slice(nextRow, sequence + 1).join("\n") + "\n");
            nextRow = sequence + 1;
            await page.waitForFunction(({ sequence, owner }) =>
                document.querySelector("#sample-count").textContent === `${sequence} samples`
                && document.querySelector("#owner").textContent === owner, { sequence, owner });
        }

        await capture(6, "How do you replace a running worker without interrupting its output?",
            "Replay the original Raspberry Pi 4B run in the workbench. The board used synthetic input.");
        await page.getByRole("button", { name: "Watch board stream" }).click();
        let nextRow = 0;
        for (const sequence of [1, 5, 10, 15, 20]) {
            await feedThrough(sequence, "baseline");
            await capture(sequence === 20 ? 4 : 0.65, "The candidate qualifies while the baseline publishes",
                `The Pi ran at a ${meta.period_ms} ms sample period with a ${meta.deadline_ms} ms decision deadline.`);
        }
        await feedThrough(21, "candidate");
        await page.getByText("candidate promoted", { exact: false }).waitFor();
        await capture(5, "Sample 21  /  The candidate takes output authority",
            "The baseline stays warm on standby during probation.");
        for (const sequence of [25, 30, 35, 40]) {
            await feedThrough(sequence, "candidate");
            await capture(sequence === 40 ? 2 : 0.65, "The candidate publishes during probation",
                "The standby baseline keeps processing the same stream.");
        }
        await feedThrough(41, "baseline");
        const rollback = page.getByText("candidate rolled back", { exact: false });
        await rollback.waitFor();
        await capture(4, "Sample 41  /  The baseline takes over on the same sample",
            "The candidate disconnects. The broker selects the current baseline result.");
        const eventsTop = await page.locator(".events").evaluate(node => node.offsetTop);
        await capture(5, "The log shows both authority changes",
            "Candidate promoted at #21. Candidate rolled back at #41 after worker disconnect.", eventsTop - 460);

        for (const sequence of [50, 60, 70, 80, 90, 100]) {
            await feedThrough(sequence, "baseline");
            await capture(0.5, "The baseline continues through sample 100",
                "The workbench count comes from broker telemetry.");
        }
        server.stdin.end(rows.slice(nextRow).join("\n") + "\n");
        await page.getByText("Board run complete", { exact: true }).waitFor();
        const totals = await page.locator("#outputs").textContent();
        const missing = await page.locator("#missing").textContent();
        if (Number(totals) !== verdict.selected_outputs || Number(missing) !== verdict.missing_receipts) {
            throw new Error("Workbench totals differ from the verified evidence");
        }
        await capture(7, `${onTime}/${verdict.requested_outputs} on-time output receipts`,
            `A separate receiver on the Pi timestamped the authority FIFO. All ${verdict.identity_matches} sequences and outputs matched.`);
        await capture(7, "Replay and verify this run from the repository",
            `Run ${meta.producer_run_id} · ShadowDeploy 6474d5a · See docs/evaluator.md for the recording and receipts.`);

        const frameRate = 25;
        let frameIndex = 0;
        for (const { name, seconds } of frames) {
            for (let copy = 0; copy < Math.round(seconds * frameRate); copy += 1) {
                const index = String(frameIndex++).padStart(5, "0");
                linkSync(join(scratch, name), join(scratch, `video-${index}.png`));
            }
        }
        execFileSync("ffmpeg", [
            "-hide_banner", "-loglevel", "error", "-y", "-framerate", String(frameRate),
            "-i", join(scratch, "video-%05d.png"), "-c:v", "libx264", "-pix_fmt",
            "yuv420p", "-movflags", "+faststart", output,
        ], { stdio: "inherit" });
    } finally {
        server.kill();
        try {
            await browser?.close();
        } finally {
            rmSync(scratch, { recursive: true, force: true });
        }
    }
}

render().catch(error => { console.error(error); process.exitCode = 1; });
