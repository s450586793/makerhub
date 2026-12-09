import { mount } from "@vue/test-utils";
import { expect, test } from "vitest";
import CronField from "./CronField.vue";

test("选择预设 emit cron", async () => {
  const w = mount(CronField, { props: { modelValue: "0 */6 * * *" } });
  await w.get("select").setValue("0 3 * * *");
  expect(w.emitted("update:modelValue")[0]).toEqual(["0 3 * * *"]);
});

test("自定义输入 emit cron", async () => {
  const w = mount(CronField, { props: { modelValue: "0 */6 * * *" } });
  await w.get("input").setValue("15 4 * * *");
  expect(w.emitted("update:modelValue")[0]).toEqual(["15 4 * * *"]);
});
