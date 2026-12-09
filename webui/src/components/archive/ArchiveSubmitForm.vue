<template>
  <section class="archive-submit surface">
    <form class="archive-submit__form" @submit.prevent="onSubmit">
      <input
        v-model="url"
        type="text"
        class="input archive-submit__input"
        placeholder="输入 MakerWorld 模型链接，例如 https://makerworld.com.cn/zh/models/..."
        aria-label="模型链接"
        :disabled="submitting"
      />
      <button
        type="submit"
        class="btn btn--primary archive-submit__btn"
        :disabled="isBlank || submitting"
      >
        {{ submitting ? '提交中...' : '归档' }}
      </button>
    </form>

    <p
      v-if="feedback"
      class="archive-submit__feedback"
      :class="feedback.isError ? 'is-error' : 'is-success'"
      :data-code="feedback.code || undefined"
    >
      {{ feedback.message }}
    </p>
  </section>
</template>

<script setup>
import { computed, ref } from 'vue'
import { submitArchive } from '../../api/archive.js'

const emit = defineEmits(['submitted'])

const url = ref('')
const submitting = ref(false)
const feedback = ref(null)

const isBlank = computed(() => url.value.trim().length === 0)

async function onSubmit() {
  const trimmed = url.value.trim()
  if (!trimmed || submitting.value) return

  submitting.value = true
  feedback.value = null
  try {
    const result = await submitArchive(trimmed)
    if (result && result.accepted === false) {
      feedback.value = {
        isError: true,
        code: result.code || 'submit_rejected',
        message: result.message || '归档提交失败',
      }
      return
    }
    url.value = ''
    if (result?.message) {
      feedback.value = {
        isError: false,
        code: '',
        message: result.message,
      }
    }
    emit('submitted', result)
  } catch (err) {
    feedback.value = {
      isError: true,
      code: err?.code || 'submit_failed',
      message: err?.message || '归档提交失败',
    }
  } finally {
    submitting.value = false
  }
}
</script>

<style scoped>
.archive-submit {
  padding: var(--space-3) var(--space-4);
}

.archive-submit__form {
  display: flex;
  align-items: center;
  gap: var(--space-2);
}

.archive-submit__input {
  flex: 1;
  min-width: 0;
}

.archive-submit__btn {
  flex-shrink: 0;
  white-space: nowrap;
}

.archive-submit__feedback {
  margin: var(--space-2) 0 0;
  padding: var(--space-2) var(--space-3);
  border-radius: var(--radius-md);
  font-size: var(--text-xs);
}

.archive-submit__feedback.is-error {
  background: var(--danger-soft);
  border: 1px solid var(--danger);
  color: var(--danger);
}

.archive-submit__feedback.is-success {
  background: var(--brand-soft);
  border: 1px solid var(--brand);
  color: var(--brand);
}

@media (max-width: 640px) {
  .archive-submit__form {
    flex-direction: column;
    align-items: stretch;
  }
}
</style>
