<template>
  <div class="file-list surface">
    <div v-if="!groups.length" class="file-list__empty">
      暂无模型文件
    </div>

    <section
      v-for="group in groups"
      :key="group.key"
      class="file-group"
    >
      <header class="file-group__header">
        <div class="file-group__title-row">
          <h3 class="file-group__title">{{ group.title }}</h3>
          <div v-if="group.instance" class="file-group__meta">
            <span v-if="group.instance.plates != null" class="file-group__pill">
              {{ group.instance.plates }} 盘
            </span>
            <span v-if="group.instance.print_time_s > 0" class="file-group__pill">
              {{ formatDuration(group.instance.print_time_s) }}
            </span>
          </div>
        </div>

        <div v-if="group.instance?.filaments?.length" class="file-group__filaments">
          <span
            v-for="(fil, idx) in group.instance.filaments"
            :key="idx"
            class="file-group__filament"
          >
            <span
              v-if="fil.color"
              class="file-group__swatch"
              :style="{ backgroundColor: fil.color }"
              aria-hidden="true"
            />
            <span>{{ formatFilament(fil) }}</span>
          </span>
        </div>
      </header>

      <ul class="file-group__rows">
        <li
          v-for="file in group.files"
          :key="file.id"
          class="file-row"
        >
          <div class="file-row__info">
            <span class="file-row__kind">{{ String(file.kind || "").toUpperCase() }}</span>
            <span class="file-row__name" :title="file.name">{{ file.name }}</span>
            <span v-if="file.size > 0" class="file-row__size">
              {{ formatBytes(file.size) }}
            </span>
          </div>

          <div class="file-row__actions">
            <template v-if="file.state === 'present'">
              <button
                v-if="file.kind === '3mf'"
                type="button"
                class="btn btn--primary file-row__btn"
                data-test="open-bambu"
                :disabled="busyFileId === file.id"
                @click="emit('open-bambu', file.id)"
              >
                {{ busyFileId === file.id ? "生成中..." : "Bambu Studio 打开" }}
              </button>
              <a
                :href="file.download_url"
                download
                class="btn file-row__btn"
              >
                <Download :size="14" aria-hidden="true" />
                <span>下载</span>
              </a>
            </template>
            <span
              v-else-if="file.state === 'verification_required'"
              class="file-row__status file-row__status--warning"
            >
              需验证
            </span>
            <span
              v-else-if="file.state === 'missing'"
              class="file-row__status file-row__status--danger"
            >
              缺失
            </span>
            <span v-else class="file-row__status">
              {{ file.state }}
            </span>
          </div>
        </li>
      </ul>
    </section>
  </div>
</template>

<script setup>
import { computed } from "vue";
import { Download } from "@lucide/vue";

const props = defineProps({
  files: {
    type: Array,
    default: () => [],
  },
  instances: {
    type: Array,
    default: () => [],
  },
  busyFileId: {
    type: Number,
    default: null,
  },
});

const emit = defineEmits(["open-bambu"]);

function formatDuration(seconds) {
  const totalMins = Math.floor(Number(seconds) / 60);
  const hours = Math.floor(totalMins / 60);
  const mins = String(totalMins % 60).padStart(2, "0");
  return `${hours}:${mins}`;
}

function formatBytes(bytes) {
  if (!bytes || bytes <= 0) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatFilament(fil) {
  const parts = [];
  if (fil.type) parts.push(fil.type);
  const weight = fil.used_g ?? fil.weight_g;
  if (weight != null) parts.push(`${weight}g`);
  return parts.join(" ") || "耗材";
}

const groups = computed(() => {
  const filesList = Array.isArray(props.files) ? props.files : [];
  const instanceList = Array.isArray(props.instances) ? props.instances : [];
  const byInstance = new Map();
  const instanceOrder = [];

  for (const inst of instanceList) {
    const id = String(inst.instance_id);
    if (!byInstance.has(id)) {
      byInstance.set(id, {
        key: `inst-${id}`,
        title: inst.title || "打印配置",
        instance: inst,
        files: [],
      });
      instanceOrder.push(id);
    }
  }

  const others = [];
  for (const file of filesList) {
    const instId = file.instance_id != null ? String(file.instance_id) : "";
    if (instId && byInstance.has(instId)) {
      byInstance.get(instId).files.push(file);
    } else {
      others.push(file);
    }
  }

  const result = [];
  for (const id of instanceOrder) {
    const grp = byInstance.get(id);
    if (grp.files.length > 0) {
      result.push(grp);
    }
  }

  if (others.length > 0) {
    result.push({
      key: "others",
      title: "其他文件",
      instance: null,
      files: others,
    });
  }

  return result;
});
</script>

<style scoped>
.file-list {
  overflow: hidden;
}

.file-list__empty {
  padding: var(--space-6);
  text-align: center;
  color: var(--muted);
}

.file-group + .file-group {
  border-top: 1px solid var(--border);
}

.file-group__header {
  display: flex;
  flex-direction: column;
  gap: var(--space-1);
  padding: var(--space-3) var(--space-4);
  background: var(--surface-soft);
  border-bottom: 1px solid var(--border);
}

.file-group__title-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-2);
}

.file-group__title {
  margin: 0;
  font-size: var(--text-sm);
  font-weight: 600;
}

.file-group__meta {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  font-size: var(--text-xs);
  color: var(--muted);
}

.file-group__pill {
  padding: 1px var(--space-2);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--surface);
  font-variant-numeric: tabular-nums;
}

.file-group__filaments {
  display: flex;
  flex-wrap: wrap;
  gap: var(--space-2);
  font-size: var(--text-xs);
  color: var(--muted);
}

.file-group__filament {
  display: inline-flex;
  align-items: center;
  gap: var(--space-1);
}

.file-group__swatch {
  width: 10px;
  height: 10px;
  border-radius: 999px;
  border: 1px solid var(--border-strong);
}

.file-group__rows {
  list-style: none;
  margin: 0;
  padding: 0;
}

.file-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: var(--space-3);
  padding: var(--space-3) var(--space-4);
}

.file-row + .file-row {
  border-top: 1px solid var(--border);
}

.file-row__info {
  display: flex;
  align-items: center;
  gap: var(--space-2);
  min-width: 0;
  flex: 1 1 240px;
}

.file-row__kind {
  flex: 0 0 auto;
  padding: 1px 6px;
  border-radius: var(--radius-sm);
  background: var(--surface-soft);
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: 11px;
  font-weight: 600;
}

.file-row__name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}

.file-row__size {
  flex: 0 0 auto;
  color: var(--muted);
  font-size: var(--text-xs);
  font-variant-numeric: tabular-nums;
}

.file-row__actions {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.file-row__btn {
  min-height: 30px;
  padding: 0 var(--space-3);
  font-size: var(--text-xs);
}

.file-row__status {
  padding: 2px var(--space-2);
  border-radius: var(--radius-sm);
  font-size: var(--text-xs);
  font-weight: 600;
}

.file-row__status--warning {
  background: rgba(217, 119, 6, 0.12);
  color: var(--color-warning);
}

.file-row__status--danger {
  background: var(--danger-soft);
  color: var(--danger);
}
</style>
