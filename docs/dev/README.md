# Working on extractAI

For people who want to change extractAI, train its models or check its numbers. To use it, start at the [docs](../README.md).

## Set up a working copy

```bash
git clone https://github.com/scrape-do/extractAI
cd extractAI
python3.13 -m venv .venv && source .venv/bin/activate     # Windows: py -3.13 -m venv .venv; .venv\Scripts\activate
pip install -e .
extractai setup --yes --types product
python -m unittest discover -s tests -t .
```

`extractai` now runs the code in this folder.

## Read next

| About | Read |
|---|---|
| the parts, and how to run one model by itself | [The engine](engine.md) |
| the twelve models: fields, settings, measurements | [Models](models.md) |
| the code map, every setting, how to add a field, a reader or a page type | [Changing the engine](modify.md) |
| training a model further, or a new page type | [Training guide](training.md), [retraining step by step](retraining.md), [what made the models good](training-method.md) |
| speed and memory on processors and GPUs | [Speed](speed.md) |
| the model files: packing, checking, installing | [Model packs](model-packs.md) |
| parsers that take over a site you read very often | [Parsers for single sites](site-parsers.md) |
| scripts, settings files and environment variables | [Reference](reference.md) |

Working with an AI agent on this code? It should read [AGENTS.md](../../AGENTS.md) first.

## Send a change

Open a pull request with one change and the reason for it. Say which tests you ran. A change to what a model answers needs its
numbers: the pages the model was tested on before, and a set of new ones ([how to measure](retraining.md#4-measure)).

## Make a release

1. Raise the version in `extractai/__init__.py` and commit.
2. `python scripts/release.py` builds the package from that commit and writes its checksum into both installers. Commit them.
3. Tag the commit `v<version>`, push the tag, and attach the package from `dist/` to the GitHub release. The installers accept
   exactly this file and no other.
4. The workflow [release.yml](../../.github/workflows/release.yml) tries the installers on Linux, macOS and Windows, then
   publishes the Docker image and the Python package. It tries them on every pull request that touches them, too.
5. Copy `install.sh` and `install.ps1` to the website. They are what `https://aiwebscraping.com/install.sh` gives people.
6. Run the commands of the [README](../../README.md) once on a clean computer. After the first release, look whether the Docker image can
   be pulled without signing in. If not, an owner of the organization makes it public in the settings of the package.
