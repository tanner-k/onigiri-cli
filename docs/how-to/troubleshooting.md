# When something looks wrong

These fixes apply to the [practice project](prepare-demo.md).

| What you see | What to try | What should happen |
| --- | --- | --- |
| The page cannot be reached | Ask the helper to confirm the server terminal is still running and open `http://127.0.0.1:8876/` on the same computer. | Today opens. |
| The helper sees “address already in use” | Stop the earlier practice server with Control+C. If that port belongs to another app, use the isolated alternate-port command below. | The practice server starts without affecting the other app. |
| You see your real projects | Check the port and ask the helper to use the printed practice-store path. | You see Community workshop / DOCS. |
| You cannot find a task | Choose **Clear filters**, select **DOCS**, then open **Projects** and **Expand all**. | DOCS-3 through DOCS-5 appear. |
| Something changed elsewhere but your page is old | Reload the page. | The latest saved state appears. |
| A card returns after you drag it to Done | Open its item page and inspect **Context** and **History**. Ask your helper to inspect the completion evidence or claim. | You can identify what still needs checking. Do not force completion to finish the tutorial. |
| A task cannot move to Working | Reload once; someone may have changed or claimed it. If it still refuses, ask the helper to inspect the task. | You avoid overwriting someone else's change. |
| You cannot find a “new project” button | Ask the helper or assistant to create the structure using the CLI. | A new plan appears after reloading. That button is not part of the current UI. |
| Old completed tasks disappeared | Enable **Show older completed and dropped tasks**. | Older tasks return; they were hidden, not deleted. |

For the helper: to use another port, substitute the exact **Practice store**
directory printed during setup:

```sh
ONIGIRI_HOME='/the/printed/practice/directory' uv run oni serve --port 8877
```

Open <http://127.0.0.1:8877/> and replace **8876** with **8877** in the
walkthrough links. Keep the directory prefix: the original setup shell's store
setting no longer applies after that shell exits.

For the helper: `uv run oni doctor --json` reports the store and installation.
When checking a practice store, prefix it with `ONIGIRI_HOME` set to the printed
practice directory. Run `uv run oni show DOCS-3 --json` with that same prefix
to inspect its current revision and claim. The [technical reference](../reference/index.md)
explains completion checks and claims.

If you get stuck, record which page and step you were on, what you expected, and
the exact visible message. Share that with the person helping you. Avoid copying
private project data into a public issue.

Return to the [QuickStart](../quickstart.md).
