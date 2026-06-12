# Plan: PHD2 autoguider support for chimera

**Date:** 2026-06-12
**Status:** Implemented and tested against PHD2 2.6.14 in simulation mode.

## Goal

Control a local [OpenPHD2 (PHD2)](https://openphdguiding.org/) instance from
chimera as a first-class `Autoguider` instrument, with a command line tool to
start/stop/dither/monitor guiding.

## Architecture

PHD2 owns the guide camera and mount connection. Chimera talks to it over the
[PHD2 event server](https://github.com/OpenPHDGuiding/phd2/wiki/EventMonitoring):
a TCP socket (default port 4400) carrying newline-delimited JSON — asynchronous
event notifications interleaved with JSON-RPC 2.0 request/response pairs.

```
chimera-guide (CLI, chimera repo)
    │  chimera bus (proxy calls + event subscriptions)
    ▼
PHD2Guiding instrument (chimera-phd2guiding plugin)  ── /Autoguider/0
    │  PHD2Client: JSON-RPC + event reader thread (this plugin)
    ▼
PHD2 event server, TCP 127.0.0.1:4400
```

## Tasks

### 1. Plugin skeleton (chimera-phd2guiding repo) — done

Generated with the cookiecutter template from
https://github.com/astroufsc/chimera-template (`include_instrument=yes`,
`include_controller=no`) and merged into the existing `uv init` stub repo.
Modern `src/` layout: `src/chimera_phd2guiding/`.

### 2. Complete the `Autoguider` interface (chimera repo) — done

`src/chimera/interfaces/autoguider.py` only had `find_star()` plus events —
no way to start/stop guiding, dither or query state. Added (branch
`autoguider-interface`):

- Methods: `start_guiding(recalibrate, wait)`, `stop_guiding()`, `abort()`,
  `is_guiding()`, `get_status()`, `dither(amount, ra_only, wait)`.
- Config: `settle_pixels`, `settle_time`, `settle_timeout`, `dither_amount`,
  `dither_ra_only` (settling semantics follow PHD2 but are guider-agnostic).
- `GuiderStatus` gained `CALIBRATING`, `SETTLING`, `PAUSED`.
- New `GuiderException`; new `dither_complete(offset, status)` event.
- Existing events kept: `offset_complete`, `guide_start`, `guide_stop`,
  `star_acquired`, `star_lost`.

### 3. PHD2 client + instrument (this repo) — done

- `src/chimera_phd2guiding/phd2_client.py` — stdlib-only threaded client.
  Reader thread dispatches `{"Event": ...}` notifications to a callback and
  routes JSON-RPC responses to pending `call()`s by id. Raises `PHD2Error` on
  RPC errors, timeouts and connection failures.
- `src/chimera_phd2guiding/instruments/phd2guiding.py` — `PHD2Guiding`
  (`ChimeraObject` + `Autoguider`). Note: the module file must be the
  lowercased class name for chimera's class loader to find it.
  - `__start__` connects; `control()` (0.1 Hz) reconnects if the link drops.
  - `start_guiding` → ensure equipment connected → `guide` RPC with settle
    params; `wait=True` blocks on the `SettleDone` event.
  - `dither` → `dither` RPC; `stop_guiding`/`abort` → `stop_capture`.
  - `find_star` → starts looping exposures if idle, retries
    `max_acquire_tries` times, raises `StarNotFoundException`.
  - `get_status` maps PHD2 app states (`Stopped/Looping/Calibrating/Guiding/
    LostLock/Paused`) to `GuiderStatus`.
  - PHD2 events → chimera events: `StarSelected→star_acquired`,
    `StarLost→star_lost`, `StartGuiding→guide_start`,
    `GuidingStopped→guide_stop`, `GuideStep→offset_complete`,
    `SettleDone` (after dither) `→dither_complete`.

### 4. CLI script (chimera repo) — done

`src/chimera/cli/guide.py` (`chimera-guide`, registered in
`[project.scripts]`). Resolves `/Autoguider/0` so any autoguider
implementation works. Actions: `--start [--recalibrate] [--nowait]`,
`--stop`, `--abort`, `--dither AMOUNT [--ra-only]`, `--find-star`,
`--monitor` (streams `offset_complete` until `guide_stop`), `--info`.

### 5. Testing — done

- Unit: `tests/chimera_phd2guiding/test_phd2_client.py` — fake PHD2 TCP
  server; events, RPC round-trip, RPC error, connection refused (5 passed).
- Live, against PHD2 2.6.14 with the "simulator" profile (`ServerMode=1`):
  server config `/tmp/chimera_phd2_test.config`, plugin installed editable
  into chimera's venv (`uv pip install --python .venv/bin/python -e
  ../chimera-phd2guiding --no-deps`). Verified: `--info` (OK/GUIDING/OFF),
  `--start` settles in ~18 s firing `guide_start`, `--dither 3.0` settles in
  ~8 s, `--monitor` streams offsets and sees `guide_stop`, `--stop`,
  `--find-star` from idle (auto-loop, star at [579.5, 153.59]).

## Follow-ups / open items

- `uv run` inside the chimera repo re-syncs the venv and uninstalls the
  editable plugin — use `uv run --no-sync` or add the plugin to a dev group.
- The old draft `src/chimera/controllers/phd2guider.py` in the chimera repo
  (untracked, depends on a nonexistent `phd2client` package) is superseded by
  this plugin and can be deleted.
- Possible interface additions: `pause()/resume()` (PHD2 `set_paused`),
  guide-camera image access (`get_star_image`), pixel scale query.
- Multiple PHD2 instances: port 4400 + instance − 1 via `phd2_port`.
- Commit: chimera changes belong on the `autoguider-interface` branch;
  plugin repo has no commits yet (initial commit pending).
