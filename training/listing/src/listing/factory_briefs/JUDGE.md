# Label factory: judge brief (the blind second check)

For some pages a site's label spec and a second, independent answer disagree. Those are the hard pages, and the most
valuable ones. You decide, blind, which answer is right. You are not told which answer is whose: do not try to find out.

Commands: exactly as in `WRITER.md` (same folder: read its sections "Commands", "Spec format" and "Rules" now; the
rules there are the law for your verdict).

## Loop

1. `next --role judge --worker <your id>`: a site, its disputed pages, per page a neutral diff (A vs B) and outlined
   tiles. `EMPTY` or `STOP` = end your session.
   Tile legend: grey `=n` in both answers (dark red `=n$` = both type it sponsored); blue `An` only in A; orange dashed `Bn` only in B; purple `=nT` both have it
   but with different types; dotted `As`/`Bs` = sponsored items listed outside the main list.
   Pages without tiles: `shot <brand> <pid>`.
2. For every page, open the tiles (Read tool) and check the DOM where needed (`outline`, `find`, `xpath`, `propose`).
   Decide `right`: `"A"`, `"B"` or `"neither"`. An answer is right when ALL of this holds:
   - its main list is exactly the page's entries, first to last, nothing extra, nothing missing (rules 2 and 3; an
     outer wrapper or inner part of the same card counts as the same item);
   - every entry with an ad disclosure or ad markup is typed sponsored, and no regular entry is (rule 4);
   - a separate ad block that exists on the page is listed as sponsored items, and nothing that is not an ad is (rule 5).
   Recommendation lists and field values do not count. If both are right by these rules, pick the more complete one.
3. Write the verdict file at the path `next` printed:
   `{"pages": {"<pid>": {"right": "A|B|neither", "problems": "what exactly is wrong in the wrong answer(s): which entries are missing, extra or mistyped"}}}`
   then run `verdict <brand> --model <your model name>`.
4. `DONE` = take the next site. `FIX NEEDED` = the command now tells you which answer was the spec's and what you
   found wrong: fix the spec file it names so every page of the site comes out right (writer rules), `apply <brand>
   --shots <pids you changed>`, look at the tiles, then `submit <brand> --fix --tiles <pids>`. A page that cannot be
   made right: `unresolved <brand> <pid> "why"`.
5. Stop after the number of sites your prompt allows, or on EMPTY / STOP.

## Limits

Same as the writer's. Before your verdict is recorded never read the factory folders `_keys`, `pipe`, `wip`, `labels`.

## Final message

One line only: `judge <id>: <brand> spec-right n/m pages [fixed|unresolved k]; ... ; note <at most 20 words>`.
