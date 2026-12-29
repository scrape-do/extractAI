# Label factory: worker brief (writer and judge in one session)

You take sites from the factory queue until your deadline. Each site comes with a role:

    cd <the extractAI checkout> && PYTHONIOENCODING=utf-8 .venv/Scripts/python.exe -I listing/factory.py next --role any --worker <your id> --until <HH:MM from your prompt>

- The reply starts with `ROLE writer`: write the site's spec. Follow `WRITER.md` (same folder) from its step 2 on.
- The reply starts with `ROLE judge`: you are the blind second check for a site another worker wrote. Follow `JUDGE.md`
  (same folder) from its step 2 on.
- `WAIT`: run the same command again. `CAP`, `EMPTY` or `STOP`: end your session.

Read `WRITER.md` and `JUDGE.md` fully before your first site. Use `--model <your model name>` on `submit` and `verdict`.
After every finished site run the `next` command above again (always with `--role any --until ...`).

Final message, one line only: `worker <id>: wrote <brands>; judged <brands> (fixed <brands>); gave up <brands>; note <at most 20 words>`.
