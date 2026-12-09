import { mount } from "@vue/test-utils";
import { describe, it, expect } from "vitest";
import ModelFileList from "./ModelFileList.vue";

const files = [
  {
    id: 1,
    kind: "3mf",
    name: "a.3mf",
    size: 10,
    state: "present",
    instance_id: "9",
    download_url: "/api/models/5/files/1",
  },
  {
    id: 2,
    kind: "3mf",
    name: "b.3mf",
    size: 0,
    state: "verification_required",
    instance_id: "8",
    download_url: "/api/models/5/files/2",
  },
  {
    id: 3,
    kind: "stl",
    name: "c.stl",
    size: 5,
    state: "present",
    instance_id: null,
    download_url: "/api/models/5/files/3",
  },
  {
    id: 4,
    kind: "stl",
    name: "d.stl",
    size: 0,
    state: "missing",
    instance_id: null,
    download_url: "/api/models/5/files/4",
  },
];

const instances = [
  {
    instance_id: "9",
    title: "0.4",
    plates: 2,
    print_time_s: 5400,
    filaments: [{ type: "PLA", color: "#ffffff", used_g: 42 }],
    file: { id: 1 },
  },
  {
    instance_id: "8",
    title: "0.6",
    plates: 1,
    print_time_s: 60,
    filaments: [],
    file: { id: 2 },
  },
];

describe("ModelFileList", () => {
  it("groups by instance and gates download by state", () => {
    const w = mount(ModelFileList, { props: { files, instances } });
    expect(w.text()).toContain("1:30");
    expect(w.text()).toContain("0:01");
    expect(w.text()).toContain("其他文件");
    expect(w.find('a[href="/api/models/5/files/1"]').exists()).toBe(true);
    expect(w.find('a[href="/api/models/5/files/2"]').exists()).toBe(false);
    expect(w.find('a[href="/api/models/5/files/4"]').exists()).toBe(false);
    expect(w.text()).toContain("需验证");
    expect(w.text()).toContain("缺失");
  });

  it("emits open-bambu for present 3mf only", async () => {
    const w = mount(ModelFileList, { props: { files, instances } });
    const btns = w.findAll('[data-test="open-bambu"]');
    expect(btns).toHaveLength(1);
    await btns[0].trigger("click");
    expect(w.emitted("open-bambu")[0]).toEqual([1]);
  });
});
