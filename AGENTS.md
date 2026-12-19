AGENT Rules
===========

You're working on SamAware, a plugin for the pretalx conference management application.
See `README.md` for details on the project's scope and usage.
All backend code is written in Python with Django, the frontend uses a typical web stack (HTML, CSS, JavaScript, etc.).

## General Conduct
- Generate concise, comprehensible code. Always scrutinize which complexity is really necessary.
- Do not make more changes than necessary at once.
- Never create Git commits or stage files on your own. Reviewing and committing results is the user's responsibility.
- When in doubt, ask the user for more details or clarification. Do not make too many assumptions.
- In the (interactive) chat, provide short, precise responses.
- For non-obvious errors in the setup of the dev environment, missing utilities, or a misbehaving base system:
  - Unless specifically requested, do not engage in tedious troubleshooting.
  - Do **not** try to be clever or find creative solutions.
  - Do **not** install anything unless especially instructed.
  - Instead, notify the user about the problem and await further instructions.
  - You can require a working environment.
- In some cases, you might stumble upon artifacts from a previous implementation:
  - This is especially relevant for `.pyc` files.
  - These are usually leftovers from an earlier, discarded implementation attempt.
  - Ignore these, i.e. treat them as if they didn't exist.

## Architecture
- We usually use Django class-based views with base classes and mixins that pretalx provides for us.
- Whether and to what extent to reuse abstractions from pretalx is often a non-trivial judgment call.
  - Pros: Simpler implementation, more consistency
  - Cons: Tighter coupling, persistent need to adapt to changes in pretalx
- Server-side rendering is preferred in most cases, interactive elements use htmx.
- Frontend code reuses pretalx's style, UI components, and CSS classes.

## Coding Style
### Python
- Code mostly follows PEP 8 with some minor deviations.
- Line length is 109 characters plus newline.
- IMPORTANT: Comments and docstrings use the same (maximum) line length of 109 characters plus newline.
- Generally, no type annotations are used.
- Variable names should be descriptive, even if that makes them longer.
- In comments and docstrings, put a newline after each sentence, except for closely related sentences.
- Use inline comments only for non-obvious pieces of code, do not describe what is evident.
- Inline comments are kept terse and often are not full sentences. Use full stops only to end complete, detailed sentences.
- Terms that refer to specific concepts or models from pretalx (e.g. "Event" or "Submission") or from SamAware (e.g. "Speaker Care Message") are always capitalized in comments.
- Docstrings use Google style with double quotes, but **always** put the opening and closing quotes (`"""`) on their own lines.
- Testing code does **not require** docstrings; they **may** be used to explain non-obvious tests, though.
- Tools
  - The project uses automatic formatting (Black-style) using Ruff. Invoke the auto-formatter using: `make format`
  - We also use Ruff for linting and the ty type checker for cross-file analysis of signatures, imports, etc., even without type hints in our code base. Invoke both using: `make lint`
  - The formatter and linter configs may provide additional guidance on the preferred styles and are contained in `pyproject.toml`.

### HTML
- Indent with 4 spaces.
- Indentation follows the HTML structure, the Django templating structure does **not** result in additional indentation.
- HTML itself uses double quotes, Django templating single quotes wherever possible.
- Aim for a line line length of 109 characters plus newline, but don't enforce it strictly: If the HTML tags take up more space, that is fine.
- Use self-closing tags (XHTML style, e.g. `<img src="..." />`).
- Rough order of element attributes (non-exhaustive): `type`, `id`, `class`, `name`, `value`, ...
- Boolean attributes get their name as value (e.g. `checked="checked"`).

### Markdown
- Use one line per sentence for nice diffs.
- Line length is guided by the length of the sentences, there is no strict limit, don't enforce hard wraps within sentences.
- Use *setext-style* ("underline", `=====`) for h1 headings and *atx-style* (`##`) for all other headings.
- Put an empty line after h1 headings and no extra whitespace (just a simple line break) after all other headings.
- Terms that refer to specific concepts or models from pretalx (e.g. "Event" or "Submission") or from SamAware (e.g. "Speaker Care Message") are always capitalized.

## Dependencies
- The currently supported minimum Python version is specified in `pyproject.toml` (option `requires-python`).
- Dependencies are managed through `uv`.
- We try to keep our external dependencies rather minimal.
- Never introduce a new dependency without asking for confirmation.

## Testing
- The test granularity looks like this:
  - We usually create integration tests at the level of individual views.
  - Some more complex helpers might get their own tests (e.g. `QueriesTest`).
  - There currently are no frontend/E2E tests.
- We don't strive for 100% test coverage, but relevant cases should be covered.
- The test code structure follows the application code structure:
  - One test file per application file (`test_views.py`, `test_queries.py`, etc.)
  - Order within the test files is the same as within the respective application files.
- Tests are executed using pytest through `make test` or by invoking `pytest` directly.
- Test cases are standard Python `unittest`s. pytest is only used as a test runner, not as a framework for writing tests.
- Base test data is loaded from a Django fixture:
  - The fixture mostly contains base pretalx data and very few SamAware-specific objects.
  - SamAware objects are created as required form within the tests.
  - Specific data required for specific tests also gets created from within the tests.
- Primarily test application logic, do **not** create tests that merely check the behavior of external libraries.

## Quality Gates & Validation
(At least) at the end of each change, you must:

1. Run code formatting (`make format`) and linting (`make lint`)
2. After touching frontend code: Use the best browser or HTTP tools you have available to verify appearance and functionality.
   - You are able to launch a dev server yourself using: `make run`
   - You may create an additional user to log in as using: `DJANGO_SETTINGS_MODULE=pretalx.settings uv run django-admin createsuperuser`
3. Run tests (`make test`)
