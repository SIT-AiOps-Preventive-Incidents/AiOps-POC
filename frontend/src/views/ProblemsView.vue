<script setup>
import ProblemRow from "@/components/domain/ProblemRow.vue";
import { usePageFacts } from "@/composables/usePageFacts";
import { usePolling } from "@/composables/usePolling";
import { RANGES } from "@/lib/incidentRange";
import { useIncidentStore } from "@/stores/incidents";
const store = useIncidentStore();
usePolling(() => store.loadList(), 6000);
const sections = [
  { key: "needsApproval", title: "Waiting for your approval", empty: "Nothing is waiting for you" },
  { key: "inProgress", title: "In progress", empty: "No incidents are being worked on" },
  { key: "recentlyClosed", title: "Recently closed", empty: "No history yet. Run a demo scenario to see one." },
];
usePageFacts(() => store.loaded ? {
  open_incidents: store.inProgress.length + store.needsApproval.length, awaiting_approval: store.needsApproval.length,
  ai_investigations: store.list.filter((i) => i.status === "analyzing").length,
  fixes_in_progress: store.list.filter((i) => i.status === "remediating" || i.status === "verifying").length,
  recent_closed_incidents: store.recentlyClosed.length,
} : {});
</script>
<template>
  <div class="page">
    <UiPageHeader eyebrow="Respond" title="Incidents" subtitle="The AI investigates each incident and tests a fix in a dry run. A fix is applied only after its owner approves it." />
    <UiSegmented v-model="store.range" :options="RANGES" label="Show" class="range" />
    <UiSkeletonPage v-if="!store.loaded" :header="false" :rows="6" />
    <template v-for="s in sections" v-else :key="s.key">
      <div class="section-label">{{ s.title }} ({{ store[s.key].length }})</div>
      <UiList>
        <ProblemRow v-for="p in store[s.key]" :key="p.id" :incident="p" />
        <UiEmpty v-if="store.loaded && !store[s.key].length">{{ s.empty }}</UiEmpty>
      </UiList>
    </template>
  </div>
</template>
<style scoped>
.range { margin-bottom: 8px; }
</style>
