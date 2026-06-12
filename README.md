# chimera-phd2guiding

Chimera plugin for autoguiding with the OpenPHD2 (PHD2) guiding software.

This is a plugin for the [Chimera observatory control system](https://github.com/astroufsc/chimera).
PHD2 owns the guide camera and the mount connection; this plugin drives it
through the [PHD2 event server](https://github.com/OpenPHDGuiding/phd2/wiki/EventMonitoring)
(TCP, default port 4400) and implements the chimera `Autoguider` interface,
translating PHD2 events (`StarSelected`, `GuideStep`, `StarLost`,
`GuidingStopped`, `SettleDone`, ...) into chimera events.

## Requirements

- A running PHD2 instance (>= 2.6) on the same machine (or a reachable host)
  with an equipment profile configured and **Tools → Enable Server** active.

## Installation

```bash
pip install -U git+https://github.com/astroufsc/chimera-phd2guiding.git
```

## Configuration Example

Add the following to your `chimera.config` file:

```yaml
guider:
  name: phd2
  type: PHD2Guiding
  phd2_host: 127.0.0.1   # host where PHD2 runs
  phd2_port: 4400        # PHD2 event server port (4400 + instance - 1)
  settle_pixels: 1.5     # guiding is settled when distance < this for settle_time
  settle_time: 10.0      # seconds below settle_pixels to consider settled
  settle_timeout: 60.0   # max seconds to wait for settling
  dither_amount: 3.0     # default dither amount (pixels)
  dither_ra_only: false  # dither only in right ascension
  recalibrate: false     # always recalibrate when starting to guide
  exptime: null          # guide exposure (s); null keeps the PHD2 setting
```

## Usage

Use the `chimera-guide` command line tool from the main chimera package:

```bash
chimera-guide --start            # acquire star, calibrate if needed, guide and settle
chimera-guide --start --nowait   # same, but return immediately
chimera-guide --dither 3.0       # dither and settle at the new position
chimera-guide --find-star        # auto-select a guide star
chimera-guide --info             # guider status
chimera-guide --monitor          # stream guide offsets until Ctrl-C
chimera-guide --stop             # stop guiding
```

Or from another chimera object / script:

```python
guider = self.get_manager().get_proxy("/Autoguider/0")
guider.start_guiding(False, True)  # recalibrate=False, wait until settled
guider.dither(3.0)
guider.stop_guiding()
```

## Testing with the PHD2 simulator

1. In PHD2, create a profile using the *Camera Simulator* camera and
   *On-camera* mount, then enable **Tools → Enable Server**.
2. Start chimera with the configuration above.
3. `chimera-guide --start` — PHD2 will loop exposures, select a star,
   calibrate and start guiding on the simulated star field.

## Development

### Setup Development Environment

```bash
# Clone the repository
git clone https://github.com/astroufsc/chimera-phd2guiding.git
cd chimera-phd2guiding

# Install dependencies
uv sync

# Install pre-commit hooks
uv run pre-commit install --install-hooks
```

### Running Tests

```bash
uv run pytest
```

### Code Quality

This project uses:
- [Ruff](https://docs.astral.sh/ruff/) for linting and formatting
- [pre-commit](https://pre-commit.com/) for automated checks

```bash
# Run linter
uv run ruff check

# Run formatter
uv run ruff format

# Run all pre-commit hooks
uv run pre-commit run --all-files
```

## License

GPL-2.0-or-later

## Contact

For more information, contact us on chimera's discussion list:
https://groups.google.com/forum/#!forum/chimera-discuss

Bug reports and patches are welcome and can be sent over our GitHub page:
https://github.com/astroufsc/chimera-phd2guiding
