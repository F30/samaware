SamAware
========

SamAware is a [pretalx](https://pretalx.com/) plugin with enhanced features for speaker care during a conference.

It is designed for conference staff taking care of speaker check-in, talk assistance, program coordination, stage operations, and similar tasks.
SamAware was originally developed for the Speakers' Desk at [Chaos Communication Congress](https://en.wikipedia.org/wiki/Chaos_Communication_Congress).

<img src="src/samaware/static/samaware/samovar.svg" alt="Stylized black and white icon of a Samovar tea pot" width="200" />

## Features
SamAware enhances the pretalx orga interface with these features:

- Dashboard with at-a-glance stats on missing speakers, unreleased schedule changes, etc.
- Incremental search for talks by title or speaker name
- Overview page for each talk gathering the relevant submission and speaker information
- List of talks with "Don't record" setting
- Lightweight task tracking for talk-specific technical requirements:
  - Assign each requirement to a pretalx team and follow its progress
  - Keep related discussion in one place
  - Export requirements as CSV
- Speaker Care Messages with internal information on a speaker that will be displayed prominently when accessing them or their talks

## Installation
SamAware requires at least pretalx version 2026.2.
It is available from PyPI and gets installed like any other pretalx plugin.
First, install the package into your pretalx installation's Python environment:

    (env) > pip install samaware

Next, you need to collect static assets:

    (env) > DJANGO_SETTINGS_MODULE=pretalx.settings django-admin collectstatic

Afterward, restart pretalx.

SamAware should now appear in the pretalx orga interface of your Event under "Settings" / "Plugins" / "Features".
You can enable it there for each Event.
You can grant Teams access under "Settings" / "SamAware" for the Event.
Before creating or editing Tech Requirements, select at least one eligible team there.

## Permissions
Users with "Can work with and change proposals" have full access to SamAware, including sensitive Tech Requirements.
Further Teams can be granted access under "Settings" / "SamAware".
pretalx itself requires each Team to have at least one permission; the least intrusive options are:

- **Can create events:** Members have no access to existing Events or their data, but can create new Events.
- **Is a reviewer:** Members cannot create anything, but can see proposals and, depending on the active review phase, may review or accept/reject them.

Access to sensitive Tech Requirements is restricted to users with "Can work with and change proposals" and members of Teams selected in "Teams with access to sensitive Tech Requirements" under "Settings" / "SamAware" (which must also be selected for general SamAware access).

## Development
### Dev Environment Setup
For local development, pretalx and SamAware must be installed in the same Python environment, optionally inside a dev container.
How to set it up depends on where pretalx itself comes from.

#### Option A: With a pretalx Release
Clone the SamAware repo, change to that source directory, and set up an environment with the latest pretalx release from PyPI using [uv](https://docs.astral.sh/uv/):

    > uv sync --group pretalx

#### Option B: With a pretalx Source Checkout
Use a [uv workspace](https://docs.astral.sh/uv/concepts/projects/workspaces/) by cloning both the pretalx and the SamAware repos next to each other and creating a `pyproject.toml` in their shared parent directory:

```toml
[tool.uv.workspace]
members = ["pretalx", "samaware"]

[tool.uv.sources]
pretalx = { workspace = true }

[tool.uv]
# Dependency cooldown, optional
exclude-newer = "3 days"
```

Then install both into a shared environment **from that parent directory**:

    > uv sync --all-packages

### Running a Development Instance
You probably need to collect static assets and apply migrations:

    > DJANGO_SETTINGS_MODULE=pretalx.settings uv run django-admin collectstatic
    > DJANGO_SETTINGS_MODULE=pretalx.settings uv run django-admin migrate

If not done already, initialize your pretalx dev instance through:

    > DJANGO_SETTINGS_MODULE=pretalx.settings uv run django-admin init

Note that pretalx also requires a running [Redis](https://redis.io) server (on localhost).

It is useful to create a demo Event for development.
This requires the "Faker" and "freezegun" Python packages.
Setting it up in the "schedule" stage provides the best starting point for SamAware development:

    > DJANGO_SETTINGS_MODULE=pretalx.settings uv run --with Faker --with freezegun django-admin create_test_event --stage schedule

Now, you should be able to start the development server by running (within the SamAware source directory):

    > make run

Make sure to have a look at the Makefile as it also provides useful targets for testing, linting, and
auto-formatting.

Finally, open the running instance in a browser and enable SamAware in the orga interface for your demo Event under "Settings" / "Plugins" / "Features".

## Security
Should you encounter any security vulnerabilities in SamAware, please report them privately.
Use GitHub vulnerability reporting or contact Felix Dreissig directly.

## Copyright
SamAware has been created by Felix Dreissig.

It is released under the ISC License.
