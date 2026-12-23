# Contributing

Bug reports and suggestions are welcome. For larger changes, please open an issue first.

## Reporting a bug

Include your NightShift version, Windows version, model, and the steps to repeat the problem. Remove names, paths, keys and private code from logs and screenshots.

## Changing the code

- `app/` uses the Python standard library only. Do not add pip packages.
- Interface source is in `mission-control/`. Run `npm ci` and `npm run build`, then copy `dist` to `app/v2/dist`.
- Interface text needs both Dutch and English.
- Try your change with a separate folder, so your own installation is not touched:

  ```powershell
  powershell -ExecutionPolicy Bypass -File .\Install.ps1 -Root "C:\Temp\nightshift-try" -Yes -NoShortcuts
  ```

- The development test suite is not part of this repository. Describe in your pull request what you checked.

By contributing, you agree that your work is released under the MIT licence.
