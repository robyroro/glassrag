import { useState } from "react";
import { readTheme, saveTheme, type ThemePreference } from "../lib/theme";

export function ThemeToggle() {
  const [theme, setTheme] = useState<ThemePreference>(readTheme);
  return (
    <label className="shell-field">
      <span>Theme</span>
      <select
        value={theme}
        onChange={(event) => {
          const next = event.target.value as ThemePreference;
          saveTheme(next);
          setTheme(next);
        }}
      >
        <option value="system">System</option>
        <option value="light">Light</option>
        <option value="dark">Dark</option>
      </select>
    </label>
  );
}
