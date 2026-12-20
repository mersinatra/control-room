# Control Room

Control Room is an offline planner for daily tasks, habits, bills and renewals. Install it on your home screen or use it in a browser. The app stores your data on this device and runs offline after the first visit.

## Using Control Room

- **Today** shows progress, pinned tasks and what’s due. Use **All areas** to filter, the star to pin up to three tasks and **See all** to expand the next three tasks into a full list. Tap a task title to edit its schedule or links.
- **Week** shows the next seven days and a weekly review.
- **Habits** tracks weekly targets, streaks and rest days. Link a task to a habit to log a day when you complete the task.
- **Bills** lists the soonest due dates first. Amber dates flag overdue bills and bills due within three days. Open **⋯** on a bill to review the schedule, see past transfers, edit details or export a calendar alert.
- **More** includes backups and a PIN privacy screen. The PIN hides the screen when you open the app or return after a minute away. Your data remains unencrypted.

Use the arrow keys, Home or End to navigate the tabs. Dialogs keep keyboard focus inside them. The PIN screen also accepts a hardware keyboard.

## Weekly bill savings

1. On **Bills**, tap **+** and enter the bill name, amount, due date and how often it repeats. **Set aside each week** sums the weekly amounts. Open **Weekly breakdown** to see each bill’s share. Example bills are excluded once you have your own. To keep an example, edit it and select **Keep as my bill and include in totals**.
2. For optional reminders, choose **⋯ → Create transfer task** and set the first date to your payday. You can also choose **Linked bill** when adding or editing a task. Each bill has room for one transfer task.
3. Move the money through your bank. Choose **Log transfer** on the bill or check off a linked task. Confirm the amount you moved. To correct it on the same day, choose **⋯ → Undo transfer**. Control Room only records transfers. If you made one combined bank transfer, log each bill’s share separately.
4. After paying the provider, choose **⋯ → Mark paid**. Recurring bills roll forward with any extra savings. One-off bills leave the open list.

For a recurring bill, the weekly amount is the annual cost divided by 52, rounded up to the next cent when necessary. A $17.99 monthly bill costs $215.88 a year, or $4.16 a week after rounding. A $51.85 quarterly bill adds $3.99 a week. Together they need $8.15 a week.

A fixed amount can leave a shortfall when you start near a deadline, miss a transfer or have a short first cycle. The app counts scheduled transfers before each due date and flags the extra needed separately. You can enter a larger amount when logging a transfer. For example, four $4.16 transfers total $16.64, so the first $17.99 bill needs another $1.35 if you have no savings yet.

One-off bills use a temporary weekly amount based on the available dates. The last transfer is capped at the remaining balance. If there are no dates left, the balance appears separately from the weekly total.

## Install

Serve this folder over HTTPS from a static host such as GitHub Pages. Open it on your phone and choose **Share → Add to Home Screen** in Safari on iOS or **Install app** in Chrome on Android.

To run locally, start a static server and open <http://localhost:8000>.

```sh
python3 -m http.server 8000
```

## Your data

The browser keeps data in `localStorage` for the current site. Use **More → Backup** before clearing site data, changing devices or switching between a preview and the live site. You can restore from a file or pasted backup text.

The weekly planner reads existing backups. It keeps recorded transfers and habit check-ins, and converts monthly bill transfer tasks from the previous preview to weekly reminders. Unrelated tasks keep their original schedules.

## Tests

Run the browser suite from the repository root.

```sh
python -m pip install 'playwright>=1.45'
python -m playwright install chromium
python -m unittest discover -s tests -v
```

Set `CHROMIUM_PATH` to a specific browser binary or to an empty string to use Playwright’s download. GitHub Actions runs this suite on pull requests and pushes to `main`.

## Development

There is no build step. The app consists of `index.html`, `sw.js`, `manifest.webmanifest` and the icons. Bump `VERSION` in `sw.js` when changing any file in its offline cache.
