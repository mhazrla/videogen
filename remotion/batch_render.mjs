import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { bundle } from "@remotion/bundler";
import { openBrowser, renderMedia, renderStill, selectComposition } from "@remotion/renderer";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);

function parseArgs(argv) {
  let manifestPath = "";
  let concurrency = Math.min(4, Math.max(2, Math.floor(os.cpus().length / 2)));
  for (let i = 2; i < argv.length; i += 1) {
    if (argv[i] === "--manifest" && argv[i + 1]) {
      manifestPath = argv[i + 1];
      i += 1;
    } else if (argv[i].startsWith("--manifest=")) {
      manifestPath = argv[i].slice("--manifest=".length);
    } else if (argv[i] === "--concurrency" && argv[i + 1]) {
      concurrency = Math.max(1, Number(argv[i + 1]) || concurrency);
      i += 1;
    } else if (argv[i].startsWith("--concurrency=")) {
      concurrency = Math.max(1, Number(argv[i].slice("--concurrency=".length)) || concurrency);
    }
  }
  return { manifestPath, concurrency };
}

async function main() {
  const { manifestPath, concurrency } = parseArgs(process.argv);
  if (!manifestPath || !fs.existsSync(manifestPath)) {
    console.error(`Manifest file not found: ${manifestPath}`);
    process.exit(2);
  }

  const manifest = JSON.parse(fs.readFileSync(manifestPath, "utf8"));
  const jobs = Array.isArray(manifest.jobs) ? manifest.jobs : [];
  if (jobs.length === 0) {
    process.stdout.write(JSON.stringify({ ok: true, bundleMs: 0, results: [] }) + "\n");
    return;
  }

  const tBundle0 = Date.now();
  const entryPoint = path.join(__dirname, "src", "index.ts");
  const publicDir = path.join(__dirname, "public");
  const bundleLocation = await bundle({
    entryPoint,
    publicDir: fs.existsSync(publicDir) ? publicDir : undefined,
  });
  const bundleMs = Date.now() - tBundle0;

  const browser = await openBrowser("chrome");
  const results = [];
  try {
    for (const job of jobs) {
      const tJob0 = Date.now();
      try {
        const inputProps = job.props;
        const composition = await selectComposition({
          serveUrl: bundleLocation,
          id: "MotionDiagram",
          inputProps,
          puppeteerInstance: browser,
        });

        if (job.stillPng) {
          fs.mkdirSync(path.dirname(job.stillPng), { recursive: true });
          const stillFrame = Number.isFinite(job.stillFrame)
            ? job.stillFrame
            : Math.max(0, Math.floor((inputProps.durationSec * inputProps.fps) / 2));
          await renderStill({
            composition,
            serveUrl: bundleLocation,
            output: job.stillPng,
            frame: stillFrame,
            imageFormat: "png",
            inputProps,
            puppeteerInstance: browser,
          });
        }

        fs.mkdirSync(path.dirname(job.outMp4), { recursive: true });
        await renderMedia({
          composition,
          serveUrl: bundleLocation,
          codec: "h264",
          pixelFormat: "yuv420p",
          imageFormat: "jpeg",
          jpegQuality: 90,
          outputLocation: job.outMp4,
          inputProps,
          concurrency,
          puppeteerInstance: browser,
          logLevel: "error",
        });

        results.push({
          beatIndex: job.beatIndex,
          ok: true,
          durationMs: Date.now() - tJob0,
        });
      } catch (err) {
        results.push({
          beatIndex: job.beatIndex,
          ok: false,
          durationMs: Date.now() - tJob0,
          error: String(err && err.message ? err.message : err).slice(0, 400),
        });
      }
    }
  } finally {
    await browser.close({ silent: false });
  }

  process.stdout.write(JSON.stringify({ ok: true, bundleMs, results }) + "\n");
}

main().catch((err) => {
  console.error(err);
  process.exit(1);
});
