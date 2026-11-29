<script setup>
import { computed, onMounted, ref } from "vue";
import { usePageFacts } from "@/composables/usePageFacts";
import { useRouter } from "vue-router";
import { api } from "@/lib/api";
import { useUiStore } from "@/stores/ui";
import { usePolling } from "@/composables/usePolling";
import { clockSec } from "@/lib/format";
const ui = useUiStore();
const router = useRouter();
const busy = ref("");
const SCEN = [
  { id: "bad_deploy", icon: "warning", title: "Bad release", what: "A new payment release (v1.3.0) has a bug. About half of all payments fail.", ai: "finds the bad commit and proposes a rollback to the last good version." },
  { id: "instance_fault", icon: "server", title: "One server behind the load balancer breaks", what: "frontend-b loses its cache; frontend-a stays fine.", ai: "reads the load balancer logs and restarts only frontend-b." },
  { id: "slow_db", icon: "clock", title: "Slow database", what: "Inventory queries take 1.6 s and the connection pool fills up.", ai: "finds where the time goes and proposes restarting inventory." },
  { id: "cpu_hog", icon: "developer_board", title: "Runaway job", what: "A batch job eats 3 CPU cores on the server.", ai: "finds the container using the CPU and proposes a restart." },
  { id: "brute_force", icon: "shield", title: "Password attack", what: "One IP tries hundreds of passwords through the firewall.", ai: "confirms it in the firewall and app logs, then proposes blocking the IP." },
];
// Offered only while the network lab (netlab/) runs; they show up on the Network page first.
const NET = [
  { id: "net_link_down", icon: "flowchart", title: "Uplink cut", what: "The cable between sw-data and the core router goes down. Payment and inventory lose their path to checkout.", ai: "checks failing checkout traces against the link state and any Suricata TCP flows in Problems." },
  { id: "net_host_port", icon: "developer_board", title: "Server port down", what: "sw-data's port toward the payment and inventory servers goes down.", ai: "marks both servers down on the map and names the switch port." },
  { id: "net_rogue_device", icon: "shield", title: "Unknown device plugged in", what: "A device nobody registered joins the app network and starts talking.", ai: "flags it as an unknown asset on the switch port where it appeared." },
];
const netAvailable = ref([]);
const listed = ref(null);   // null until loaded: show the shop list meanwhile
onMounted(async () => {
  try {
    listed.value = await api.scenarios.list();
    netAvailable.value = listed.value.filter((id) => id.startsWith("net_"));
  } catch { netAvailable.value = []; }
});
const shopScen = computed(() => (listed.value ? SCEN.filter((s) => listed.value.includes(s.id)) : SCEN));

// AnoMod (MSR'26): incidents recorded on a real SocialNetwork deployment, replayed live. The case name says what broke.
const SVC = { Media: "media", MediaService: "media", SocialGraph: "social-graph", UserTimeline: "user-timeline",
  HomeTimeline: "home-timeline", TextService: "text", UserService: "user" };
function describe(id) {
  const c = id.slice("anomod:".length);
  const [kind, ...rest] = c.split("_");
  const svc = SVC[rest[rest.length - 1]] || rest.join(" ");
  if (kind === "Perf") return { icon: "developer_board", title: `Resource fault: ${rest.join(" ").toLowerCase()}`, what: "The machine under SocialNetwork runs out of a resource while users keep posting and reading." };
  if (kind === "Svc") return { icon: "server", title: `${svc}-service killed`, what: `The ${svc}-service container is killed mid-traffic and comes back.` };
  if (kind === "DB") return { icon: "database", title: `${svc} cache capped`, what: `The Redis cache behind ${svc}-service is limited, so lookups miss and fall through.` };
  if (kind === "Code") return { icon: "code", title: `${svc}-service stops answering`, what: `A code-level fault stops ${svc}-service; its callers start failing.` };
  return { icon: "warning", title: c.replace(/_/g, " "), what: "A recorded fault." };
}
const anomod = computed(() => (listed.value || []).filter((id) => id.startsWith("anomod:")).map((id) => ({ id, ...describe(id) })));
async function run(id) {
  busy.value = id;
  try {
    await api.scenarios.run(id);
    ui.toast(id === "reset" ? "Everything reset" : id.startsWith("net_") ? "Started. Opening Fleet…" : "Started. Opening Incidents…");
    if (id !== "reset") setTimeout(() => router.push(id.startsWith("net_") ? "/network" : "/problems"), 900);
  } catch (e) { ui.toast(e.message); } finally { busy.value = ""; }
}
// Load test: traffic to a service we monitor, with a line every 10 s of what was sent and what the detector sees
const lt = ref({ profiles: {}, runs: [] });
const services = ref([]);
const form = ref({ service: "", url: "", profile: "gentle" });
const ltBusy = ref(false);
const running = computed(() => lt.value.runs.find((r) => r.state === "running"));
const shown = computed(() => running.value || lt.value.runs[0]);
async function loadLt() { try { lt.value = await api.loadTests.list(); } catch { /* no permission or offline */ } }
usePolling(loadLt, 5000);
onMounted(async () => {
  try { services.value = (await api.services.list("service,network,process")).map((x) => ({ name: x.service, host: (x.hosts || [])[0] })); } catch { services.value = []; }
});
async function startLt() {
  ltBusy.value = true;
  try { await api.loadTests.start({ service: form.value.service, url: form.value.url || undefined, profile: form.value.profile }); await loadLt(); ui.toast("Load test started"); }
  catch (e) { ui.toast(e.message); } finally { ltBusy.value = false; }
}
async function stopLt() { if (running.value) { await api.loadTests.stop(running.value.id); await loadLt(); } }
const ms = (v) => (v == null ? "-" : `${Math.round(v).toLocaleString()} ms`);

usePageFacts(() => ({ available_scenarios: listed.value?.filter((id) => id !== "reset").length,
  ...(busy.value ? { demo_starting: 1 } : {}),
}));
</script>
<template>
  <div class="page">
    <UiPageHeader eyebrow="Demo & tools" title="Demo scenarios" subtitle="Break something on purpose and watch the AI find and fix it. Detection takes about 40 s, the AI another 1-3 minutes." />
    <template v-if="anomod.length">
      <h3 class="sec sec--first">SocialNetwork (AnoMod, recorded on a real deployment)</h3>
      <p class="small muted note">Each run replays the logs and traces AnoMod recorded while the fault was injected, re-timed to now. Detection and root cause come from SIT-AIOPS, not from the recording.</p>
      <UiList>
        <UiListRow v-for="s in anomod" :key="s.id" :title="s.title" :detail="s.what">
          <template #leading><UiAppTile :icon="s.icon" color="var(--c-warn)" /></template>
          <template #accessory><UiButton size="sm" :loading="busy === s.id" @click="run(s.id)">Start</UiButton></template>
        </UiListRow>
      </UiList>
    </template>
    <UiList v-if="shopScen.length">
      <UiListRow v-for="s in shopScen" :key="s.id" :title="s.title" :detail="`${s.what} The AI ${s.ai}`">
        <template #leading><UiAppTile :icon="s.icon" color="var(--c-warn)" /></template>
        <template #accessory><UiButton size="sm" :loading="busy === s.id" @click="run(s.id)">Start</UiButton></template>
      </UiListRow>
    </UiList>
    <template v-if="netAvailable.length">
      <h3 class="sec">Network</h3>
      <UiList>
        <UiListRow v-for="s in NET.filter((n) => netAvailable.includes(n.id))" :key="s.id" :title="s.title" :detail="`${s.what} SIT-AIOPS ${s.ai}`">
          <template #leading><UiAppTile :icon="s.icon" color="var(--c-warn)" /></template>
          <template #accessory><UiButton size="sm" :loading="busy === s.id" @click="run(s.id)">Start</UiButton></template>
        </UiListRow>
      </UiList>
    </template>
    <h3 class="sec">Load test</h3>
    <p class="small muted note">Sends traffic to a service RadarOps monitors and writes a line every 10 seconds: what was sent, and what the detector makes of it. At most 30 users, one run at a time.</p>
    <UiCard>
      <div class="lt-form">
        <label class="lt-f"><span class="small muted">Service</span>
          <select v-model="form.service" class="sel" aria-label="Service" :disabled="!!running">
            <option value="" disabled>Choose a service</option>
            <option v-for="s in services" :key="s.name" :value="s.name">{{ s.name }}{{ s.host ? ` (${s.host})` : "" }}</option>
          </select></label>
        <UiField v-model="form.url" label="Address (optional)" placeholder="the service's own address" :disabled="!!running" />
        <UiSegmented v-model="form.profile" label="Load" :options="Object.entries(lt.profiles).map(([value, p]) => ({ value, label: p.label }))" />
        <UiButton v-if="!running" :disabled="!form.service" :loading="ltBusy" @click="startLt">Start load test</UiButton>
        <UiButton v-else variant="danger" @click="stopLt">Stop</UiButton>
      </div>
      <template v-if="shown">
        <p class="small mt-2"><b>{{ shown.service }}</b> · {{ shown.url }} · {{ shown.label }} · started by {{ shown.started_by }} · {{ shown.state }}
          · {{ shown.totals?.requests || 0 }} requests, {{ shown.totals?.errors || 0 }} failed</p>
        <p v-if="shown.incidents?.length" class="small">Incidents opened during the run:
          <router-link v-for="i in shown.incidents" :key="i.id" :to="`/problems/${i.id}`" class="lt-inc">P-{{ i.id }} {{ i.title }}</router-link></p>
        <div class="lt-log"><table>
          <thead><tr><th>Time</th><th>Users</th><th>Requests</th><th>Failed</th><th>p95</th><th>Limit</th><th>What the detector sees</th></tr></thead>
          <tbody><tr v-for="(l, i) in [...(shown.log || [])].reverse()" :key="i">
            <td>{{ clockSec(l.ts) }}</td><td>{{ l.users }}</td><td>{{ l.requests }}</td><td>{{ l.errors }}</td>
            <td>{{ ms(l.p95_ms) }}</td><td>{{ ms(l.seen?.limit_high) }}</td><td>{{ l.note }}</td></tr>
            <tr v-if="!(shown.log || []).length"><td colspan="7" class="muted">The first line comes after 10 seconds</td></tr></tbody>
        </table></div>
      </template>
    </UiCard>
    <UiList class="mt"><UiListRow title="Reset everything" subtitle="Clears injected faults, the attack, the firewall block list and any network fault">
      <template #leading><UiAppTile icon="arrow_sync" color="var(--c-neutral)" /></template>
      <template #accessory><UiButton variant="tint" size="sm" :loading="busy === 'reset'" @click="run('reset')">Reset</UiButton></template></UiListRow></UiList>
  </div>
</template>
<style scoped>
.sec { font-size: var(--fs-sm); font-weight: 600; color: var(--c-text-2); margin: 22px 0 8px; }
.sec--first { margin-top: 0; }
.note { margin: -4px 0 10px; }
.lt-form { display: grid; grid-template-columns: minmax(180px, 1fr) minmax(200px, 1.4fr) auto auto; gap: 12px; align-items: end; }
@media (max-width: 900px) { .lt-form { grid-template-columns: 1fr; } }
.lt-f { display: flex; flex-direction: column; gap: 4px; }
.sel { background: var(--c-fill); border: 0; border-radius: var(--radius-sm); padding: 8px 10px; color: inherit; }
.lt-inc { margin-left: 8px; }
.lt-log { overflow-x: auto; margin-top: 10px; }
.lt-log table { width: 100%; border-collapse: collapse; font-size: var(--fs-sm); }
.lt-log th, .lt-log td { text-align: left; padding: 6px 8px; border-bottom: 1px solid var(--c-separator); white-space: nowrap; }
.lt-log td:last-child { white-space: normal; }
</style>
