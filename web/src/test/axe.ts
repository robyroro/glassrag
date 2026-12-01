import axe from "axe-core";
import { expect } from "vitest";

/** Fail on any axe violation. Colour contrast is covered by tokens.test.ts (jsdom has no layout). */
export async function expectNoAxeViolations(container: Element): Promise<void> {
  const results = await axe.run(container, { rules: { "color-contrast": { enabled: false } } });
  expect(results.violations.map((v) => `${v.id}: ${v.help} (${v.nodes.length})`)).toEqual([]);
}
