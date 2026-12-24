# Contributing

Bug reports, new models and pull requests are welcome. For a larger change please open an issue first.

## Never publish private data

The registers of a station also hold its serial number, passwords, addresses and the name of your Wi-Fi. Never put a raw capture into an issue,
a test or a commit. The diagnostics file shows values only of the registers whose meaning is known (`PUBLISHED` in `registers.py`: those of the
entities and those in `KNOWN`), and of everything else only where a block begins and how long it is. What is in `MASKED` is never shown, even if it
is in one of the tables by mistake; the test data has invented texts in its place.

Of a station of an unknown model the file holds the values of the same registers. We know their meaning only from the supported models: there a number may mean
something else, perhaps something private. So look through such a file before you publish it.

- A register gets into `KNOWN` only when it is known what it holds.
- A register goes off the list `MASKED` only when it is known what it holds on every supported model.

## Running the tests

The tests never need a real station, and they must never contact one.

**Unit tests**: protocol, registers, relay, texts. Python 3.12 or later, no packages, about a minute:

```
cd tests
python -B -m unittest discover -s unit
```

They open local sockets, which the pytest plugin of Home Assistant forbids. That is why they run with `unittest`.

**Tests in Home Assistant**: setup, entities, storage, diagnostics. They need docker. On Linux, from the root of the repository:

```
docker build -t bluetti-lan-test tests
docker run --rm --network none -e PYTHONDONTWRITEBYTECODE=1 -v "$PWD:/work:ro" -w /work/tests bluetti-lan-test python -m pytest ha -q --tb=short
```

If docker is on another machine that you reach with ssh, build the image there and use `bash tests/run-in-image.sh unit` or `bash tests/run-in-image.sh ha`.

**A whole Home Assistant with fake stations**. This script works only over ssh, for your own machine too. The image `bluetti-lan-test` must be on that
host. Run it with `first`, then `second`, then `clean`:

```
TEST_HOST=user@host TEST_KEY=~/.ssh/key bash tests/e2e/run.sh first
```

It uses the real time limits, so it takes some minutes. Not a part of the checks on GitHub.

Both scripts explain their variables at the top.

GitHub runs the unit tests, the tests in Home Assistant, hassfest and the HACS validation for every pull request.

## Where things are

| File | What |
|---|---|
| `protocol.py` | Frames, commands and `WRITABLE`, the list of everything that may ever be written |
| `registers.py` | The table that all entities come from |
| `station.py` | State and commands of one station |
| `relay.py` | Connections of the stations and of the cloud |
| `translations/`, `strings.json`, `icons.json` | Texts and icons. `strings.json` is the same as `translations/en.json` |

All of them are in `custom_components/bluetti_lan`. The first four do not import Home Assistant.

## Rules for controls

A wrong write can switch off what is connected to a station, or change its settings. So:

- **A control gets `verified=True` only after its register was written and restored on a real station**: write another allowed value, see that the
  station confirms it and that the BLUETTI app shows it, then write the old value back. Name the model and the firmware version in the pull request.
- Without `verified=True` the integration shows the register as a read-only diagnostic entity. That is the right form for a new one.
- `verified` holds for all models that are not experimental. An experimental model (`EXPERIMENTAL` in `registers.py`) has no controls at all, verified or not: its
  settings are shown read-only, and `station.py` refuses every command to it.
- If a control is proven on one model and wrong on another, the table has to learn the difference first.
- A new control must also be in `WRITABLE` in `protocol.py`. The list is written out a second time on purpose, and a test compares the two.
- Never add these registers: 2006 (control event), 2013 (power off), 2206 (factory reset), 2246 (generator).

Before you test the AC output: whatever is connected loses its power, perhaps also the router or Home Assistant itself. The way back is then
the button on the station.

## Adding a model

You need the station and the BLUETTI app to compare with.

1. Let the station connect. Home Assistant shows a repair issue with the model text. The diagnostics list the blocks of registers that it sends, and the values of those
   registers that the integration knows from other models. **Look through the file first**: a number may mean something else on your model, perhaps something private.
   Then open an issue with the form "New model".
2. In your own copy of `registers.py`, add the model text to `MODELS` and the name that you give it there to `EXPERIMENTAL`, then restart Home Assistant.
3. The station now appears as a device with the readings in `EXPERIMENTAL_KEYS`. No control appears, and commands are refused. The values of all other registers that the
   integration knows are in the diagnostics.
4. Compare every entity with the app: on the grid, on battery, with a load, and with solar input if you can. A register that means something else on
   this model must not be shown. In a setting, 404 means "not supported". In a reading it may be a real value: 404 W, or 40.4 kWh in the energy
   counters 150-157.
5. The cells: register 6300 holds their number, and `CELL_COUNTS` lists the numbers that are accepted. The cells begin at 6302, the temperature
   sensors follow them. An experimental model gets no entities for them.
6. Check that the new model has nothing private in a register that the diagnostics show (`PUBLISHED`). This matters from step 1 on.
7. To try a control, take the name out of `EXPERIMENTAL` in your own copy **and set all other controls in `CONTROLS` to `verified=False`**. Otherwise your station gets
   all of them, although nobody has tried them on this model. All other readings appear then, too, also the energy counters: do this only after step 4, or in a test
   installation. Then test the control as described above, and go on with the next one.
8. Add the values to `GOLDEN` in `tests/unit/golden.py`, without the masked registers. Invent the clock, the region and the counters, too, also the
   energies: BLUETTI's cloud has the same numbers, so they would single out your station. The text at the top of the file lists these registers. The
   same holds for any other value that you cannot explain. Extend the tests that name the two models with full support (`EXPECTED` in `test_registers.py`,
   `SERIAL` and `SERIAL_100` in `helpers.py`). For an experimental model extend `CODES` in `test_registers.py`.
9. In the pull request, say what you have compared with the app and what you could not check.

## Texts

Each new text goes into `strings.json` and into every file in `translations/`; a test compares them. If you do not speak one of the languages, put the
English text there and say so in the pull request.

Another language is welcome: copy `translations/en.json` to `translations/<language code>.json` and translate the values. Keep the keys and the
placeholders in braces; the same test checks them.

## Releases

The version in `manifest.json`, the tag, the name of the release and the heading in `CHANGELOG.md` are the same.
