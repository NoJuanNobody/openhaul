const state = {
  places: [],
  rides: [],
  fleet: [],
  chauffeurs: [],
  dashboard: null,
  map: null,
  trackedRideId: localStorage.getItem("oh_tracked_ride") || "",
};

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => [...document.querySelectorAll(sel)];

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    throw new Error(data.detail || `Request failed (${res.status})`);
  }
  return data;
}

function money(n) {
  return `$${Number(n || 0).toFixed(2)}`;
}

function fmtTime(epoch) {
  if (!epoch) return "—";
  return new Date(epoch * 1000).toLocaleString();
}

function selectedPlace(id) {
  return state.places.find((p) => p.id === id);
}

function bookingPayload() {
  const form = $("#booking-form");
  const pickup = selectedPlace(form.pickup_id.value);
  const dropoff = selectedPlace(form.dropoff_id.value);
  const scheduled = form.schedule_type.value === "SCHEDULED";
  let scheduledEpoch = null;
  if (scheduled && form.scheduled_local.value) {
    scheduledEpoch = Math.floor(new Date(form.scheduled_local.value).getTime() / 1000);
  }
  return {
    rider_name: form.rider_name.value,
    rider_phone: form.rider_phone.value,
    pickup_label: pickup.label,
    dropoff_label: dropoff.label,
    pickup_lat: pickup.lat,
    pickup_lng: pickup.lng,
    dropoff_lat: dropoff.lat,
    dropoff_lng: dropoff.lng,
    vehicle_class: form.vehicle_class.value,
    priority: form.priority.value,
    passenger_count: Number(form.passenger_count.value),
    scheduled,
    scheduled_pickup_epoch_s: scheduledEpoch,
    flight_number: form.flight_number.value,
    vip_notes: form.vip_notes.value,
  };
}

async function refreshQuote() {
  if (!state.places.length) return;
  try {
    const payload = bookingPayload();
    const quote = await api("/api/quotes", { method: "POST", body: JSON.stringify(payload) });
    $("#quote-breakdown").innerHTML = `
      <dt>Base fare</dt><dd>${money(quote.base_fare_usd)}</dd>
      <dt>Distance (${quote.trip_miles} mi)</dt><dd>${money(quote.distance_usd)}</dd>
      <dt>Time (${quote.estimated_minutes} min)</dt><dd>${money(quote.time_usd)}</dd>
      <dt>Airport surcharge</dt><dd>${money(quote.airport_surcharge_usd)}</dd>
      <dt>Executive surcharge</dt><dd>${money(quote.executive_surcharge_usd)}</dd>
      <dt>VIP / security</dt><dd>${money(quote.vip_surcharge_usd)}</dd>
      <dt>Scheduling fee</dt><dd>${money(quote.scheduling_fee_usd)}</dd>
      <dt>Extra passengers</dt><dd>${money(quote.extra_passenger_usd)}</dd>
      <dt class="total">Total</dt><dd class="total">${money(quote.total_usd)}</dd>
    `;
  } catch (err) {
    $("#quote-breakdown").innerHTML = `<dt>Quote unavailable</dt><dd>${err.message}</dd>`;
  }
}

function fillPlaceSelects() {
  const options = state.places
    .map((p) => `<option value="${p.id}">${p.label}</option>`)
    .join("");
  $("#pickup-id").innerHTML = options;
  $("#dropoff-id").innerHTML = options;
  $("#pickup-id").value = "canal";
  $("#dropoff-id").value = "msy";
}

function renderTrack(ride) {
  if (!ride) {
    $("#track-result").innerHTML = "<p class='muted'>No ride loaded.</p>";
    return;
  }
  const pin = ride.handoff_pin
    ? `<p>Handoff PIN <span class="pin">${ride.handoff_pin}</span></p>`
    : "";
  $("#track-result").innerHTML = `
    <p><span class="badge ${ride.status}">${ride.status}</span> · ${ride.priority}</p>
    <p><strong>${ride.pickup_label}</strong> → ${ride.dropoff_label}</p>
    <p>${ride.vehicle ? `${ride.vehicle.make} ${ride.vehicle.model} · ${ride.vehicle.plate}` : "Awaiting assignment"}</p>
    <p>${ride.chauffeur ? `Chauffeur ${ride.chauffeur.name}` : ""}</p>
    ${pin}
    <p>Quoted ${money(ride.quote.total_usd)}</p>
    <p class="muted">Updated ${fmtTime(ride.updated_at)}</p>
  `;
}

async function trackRide(rideId) {
  const ride = await api(`/api/rides/${rideId}?audience=rider`);
  state.trackedRideId = ride.id;
  localStorage.setItem("oh_tracked_ride", ride.id);
  $("#track-id").value = ride.id;
  renderTrack(ride);
}

function drawMap(mapState) {
  const canvas = $("#ops-map");
  const ctx = canvas.getContext("2d");
  const w = canvas.width;
  const h = canvas.height;
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = "#0d131c";
  ctx.fillRect(0, 0, w, h);

  const minLat = 29.90, maxLat = 30.04, minLng = -90.28, maxLng = -89.94;
  const project = (lat, lng) => ({
    x: ((lng - minLng) / (maxLng - minLng)) * (w - 40) + 20,
    y: (1 - (lat - minLat) / (maxLat - minLat)) * (h - 40) + 20,
  });

  ctx.strokeStyle = "#243140";
  ctx.lineWidth = 1;
  for (let i = 0; i < 8; i++) {
    ctx.beginPath();
    ctx.moveTo(20, 20 + i * 55);
    ctx.lineTo(w - 20, 20 + i * 55);
    ctx.stroke();
  }

  ctx.fillStyle = "#8b97a8";
  ctx.font = "12px Source Sans 3";
  const labeled = new Set(["msy", "canal", "jackson", "garden"]);
  (mapState.places || []).forEach((place) => {
    const p = project(place.lat, place.lng);
    ctx.fillRect(p.x - 2, p.y - 2, 4, 4);
    if (labeled.has(place.id)) {
      ctx.fillText(place.label.split(",")[0], p.x + 6, p.y - 4);
    }
  });

  (mapState.rides || []).forEach((ride) => {
    const a = project(ride.pickup_lat, ride.pickup_lng);
    const b = project(ride.dropoff_lat, ride.dropoff_lng);
    ctx.strokeStyle = ride.priority === "VIP_SECURITY" ? "#d4654f" : "#c6a46a";
    ctx.beginPath();
    ctx.moveTo(a.x, a.y);
    ctx.lineTo(b.x, b.y);
    ctx.stroke();
    ctx.fillStyle = "#f4efe4";
    ctx.beginPath();
    ctx.arc(a.x, a.y, 4, 0, Math.PI * 2);
    ctx.fill();
  });

  (mapState.vehicles || []).forEach((veh) => {
    const p = project(veh.lat, veh.lng);
    ctx.fillStyle = veh.availability === "AVAILABLE" ? "#c6a46a" : "#7f8b99";
    ctx.beginPath();
    ctx.arc(p.x, p.y, 7, 0, Math.PI * 2);
    ctx.fill();
    ctx.fillStyle = "#f4efe4";
    ctx.fillText(veh.plate, p.x + 8, p.y + 4);
  });
}

function renderKpis(dash) {
  const items = [
    ["Available cars", dash.available_vehicles],
    ["Online chauffeurs", dash.online_chauffeurs],
    ["Open requests", dash.open_requests],
    ["Active rides", dash.active_rides],
    ["Monthly lease", money(dash.monthly_lease_obligation_usd)],
    ["Completed margin", `${money(dash.completed_margin_usd)} · ${dash.completed_margin_pct}%`],
  ];
  $("#kpi-row").innerHTML = items
    .map(([label, value]) => `<div class="kpi"><span>${label}</span><strong>${value}</strong></div>`)
    .join("");
}

function renderAlerts(dash) {
  if (!dash.mileage_alerts.length) {
    $("#alert-list").innerHTML = "<p class='muted'>All leased units are inside mileage allowance.</p>";
    return;
  }
  $("#alert-list").innerHTML = dash.mileage_alerts
    .map(
      (a) => `<div class="alert-card"><span class="badge ${a.alert_level}">${a.alert_level}</span>
      <strong>${a.plate}</strong> · ${a.utilization_pct.toFixed(1)}% used · ${a.remaining_miles.toFixed(0)} mi remaining</div>`
    )
    .join("");
}

function renderEconomics(rides) {
  const rows = rides.filter((r) => r.economics);
  if (!rows.length) {
    $("#econ-table").innerHTML = "<p class='muted'>Completed trips will post margin here.</p>";
    return;
  }
  $("#econ-table").innerHTML = `<div class="table-wrap"><table><thead><tr>
    <th>Ride</th><th>Revenue</th><th>Lease $/mi</th><th>Pay</th><th>Margin</th>
  </tr></thead><tbody>
    ${rows
      .map(
        (r) => `<tr>
        <td>${r.id}</td>
        <td>${money(r.economics.revenue_usd)}</td>
        <td>${money(r.economics.lease_cost_per_mile_usd)}</td>
        <td>${money(r.economics.chauffeur_pay_usd)}</td>
        <td>${money(r.economics.gross_margin_usd)} (${r.economics.gross_margin_pct}%)</td>
      </tr>`
      )
      .join("")}
  </tbody></table></div>`;
}

function nextStates(status) {
  return {
    REQUESTED: ["DISPATCH"],
    DISPATCHED: ["CHAUFFEUR_EN_ROUTE", "CANCELED"],
    CHAUFFEUR_EN_ROUTE: ["ARRIVED", "CANCELED"],
    ARRIVED: ["IN_TRANSIT", "CANCELED", "DISPUTED"],
    IN_TRANSIT: ["COMPLETED", "DISPUTED"],
    COMPLETED: ["DISPUTED"],
    DISPUTED: ["COMPLETED"],
  }[status] || [];
}

function renderRideBoard(rides) {
  $("#ride-board").innerHTML = rides
    .map((ride) => {
      const actions = nextStates(ride.status)
        .map((step) => `<button data-ride="${ride.id}" data-step="${step}">${step.replaceAll("_", " ")}</button>`)
        .join("");
      return `<article class="ride-card">
        <div><span class="badge ${ride.status}">${ride.status}</span> <strong>${ride.id}</strong> · ${ride.priority}</div>
        <div>${ride.rider_name} · ${ride.pickup_label} → ${ride.dropoff_label}</div>
        <div class="muted">${ride.vehicle_class} · ${money(ride.quote.total_usd)} · ${ride.chauffeur ? ride.chauffeur.name : "unassigned"}</div>
        <div class="ride-actions">${actions}</div>
      </article>`;
    })
    .join("");
}

function renderFleet(vehicles) {
  $("#fleet-table").innerHTML = `<div class="table-wrap"><table><thead><tr>
    <th>Vehicle</th><th>Lease</th><th>Miles</th><th>Coverage</th><th>Chauffeur</th><th></th>
  </tr></thead><tbody>
    ${vehicles
      .map(
        (v) => `<tr>
        <td><strong>${v.make} ${v.model}</strong><br>${v.plate} · ${v.vehicle_class}<br><span class="badge ${v.availability}">${v.availability}</span><br><span class="muted">${v.notes || ""}</span></td>
        <td>${v.lease_provider}<br>${money(v.monthly_lease_usd)}/mo<br>${v.lease_start} → ${v.lease_end}</td>
        <td>${v.miles_used_this_month.toFixed(0)} / ${v.monthly_mileage_cap}<br>
          <span class="badge ${v.lease_status.alert_level}">${v.lease_status.alert_level}</span>
          · odo ${v.odometer_miles.toFixed(0)}</td>
        <td>Auto ${v.commercial_auto_status}<br>HNOA ${v.hnoa_coverage_status}<br>${v.maintenance_status}<br>Inspect ${fmtTime(v.inspection_expires_epoch_s)}</td>
        <td>${v.chauffeur ? v.chauffeur.name : "Unassigned"}</td>
        <td class="fleet-actions"><button data-edit="${v.id}">Edit</button></td>
      </tr>`
      )
      .join("")}
  </tbody></table></div>`;
}

function fillChauffeurSelect() {
  $("#chauffeur-select").innerHTML =
    `<option value="">Unassigned</option>` +
    state.chauffeurs.map((c) => `<option value="${c.id}">${c.name}</option>`).join("");
}

function fillVehicleForm(vehicle) {
  const form = $("#vehicle-form");
  $("#vehicle-form-title").textContent = vehicle ? `Edit ${vehicle.plate}` : "Add leased vehicle";
  const values = vehicle || {
    id: "",
    make: "",
    model: "",
    year: 2024,
    plate: "",
    vin: "",
    vehicle_class: "EXECUTIVE_SEDAN",
    color: "Black",
    lease_provider: "Meridian Fleet Lease",
    monthly_lease_usd: 2400,
    monthly_mileage_cap: 2000,
    miles_used_this_month: 0,
    odometer_miles: 0,
    availability: "AVAILABLE",
    assigned_chauffeur_id: "",
    commercial_auto_status: "ACTIVE",
    hnoa_coverage_status: "ACTIVE",
    current_lat: 29.9511,
    current_lng: -90.0715,
    lease_start: "2026-01-01",
    lease_end: "2028-12-31",
    notes: "",
  };
  Object.entries(values).forEach(([key, value]) => {
    if (form.elements[key]) form.elements[key].value = value ?? "";
  });
}

async function loadOps() {
  const [dash, rides, mapState] = await Promise.all([
    api("/api/ops/dashboard"),
    api("/api/rides?audience=ops"),
    api("/api/ops/map"),
  ]);
  state.dashboard = dash;
  state.rides = rides.rides;
  renderKpis(dash);
  renderAlerts(dash);
  renderEconomics(state.rides);
  renderRideBoard(state.rides);
  drawMap(mapState);
}

async function loadFleet() {
  const [fleet, chauffeurs] = await Promise.all([api("/api/fleet"), api("/api/chauffeurs")]);
  state.fleet = fleet.vehicles;
  state.chauffeurs = chauffeurs.chauffeurs;
  fillChauffeurSelect();
  renderFleet(state.fleet);
}

async function boot() {
  const places = await api("/api/places");
  state.places = places.places;
  fillPlaceSelects();
  await refreshQuote();
  if (state.trackedRideId) {
    try { await trackRide(state.trackedRideId); } catch (_) { /* stale id */ }
  }
}

$$(".nav-btn").forEach((btn) => {
  btn.addEventListener("click", async () => {
    $$(".nav-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    $$(".view").forEach((v) => v.classList.remove("active"));
    $(`#view-${btn.dataset.view}`).classList.add("active");
    if (btn.dataset.view === "dispatch") await loadOps();
    if (btn.dataset.view === "fleet") await loadFleet();
  });
});

$("#schedule-type").addEventListener("change", (e) => {
  $("#schedule-wrap").classList.toggle("hidden", e.target.value !== "SCHEDULED");
  refreshQuote();
});

$("#booking-form").addEventListener("input", refreshQuote);
$("#booking-form").addEventListener("change", refreshQuote);
$("#booking-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const ride = await api("/api/rides", { method: "POST", body: JSON.stringify(bookingPayload()) });
    $("#booking-status").textContent = `Reserved ${ride.id}. Quote ${money(ride.quote.total_usd)}.`;
    await trackRide(ride.id);
  } catch (err) {
    $("#booking-status").textContent = err.message;
  }
});

$("#track-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    await trackRide($("#track-id").value.trim());
  } catch (err) {
    $("#track-result").innerHTML = `<p>${err.message}</p>`;
  }
});

$("#btn-match").addEventListener("click", async () => {
  await api("/api/ops/match", { method: "POST", body: "{}" });
  await loadOps();
});
$("#btn-tick").addEventListener("click", async () => {
  await api("/api/ops/tick", { method: "POST", body: "{}" });
  await loadOps();
});
$("#btn-refresh-ops").addEventListener("click", loadOps);

$("#ride-board").addEventListener("click", async (e) => {
  const btn = e.target.closest("button");
  if (!btn) return;
  const rideId = btn.dataset.ride;
  const step = btn.dataset.step;
  try {
    if (step === "DISPATCH") {
      await api(`/api/rides/${rideId}/dispatch`, { method: "POST", body: "{}" });
    } else if (step === "IN_TRANSIT") {
      const pin = prompt("Enter rider handoff PIN");
      if (!pin) return;
      await api(`/api/rides/${rideId}/transition`, {
        method: "POST",
        body: JSON.stringify({ to_state: "IN_TRANSIT", pin }),
      });
    } else if (step === "CANCELED") {
      await api(`/api/rides/${rideId}/cancel`, { method: "POST", body: "{}" });
    } else if (step === "DISPUTED") {
      await api(`/api/rides/${rideId}/dispute`, { method: "POST", body: "{}" });
    } else {
      await api(`/api/rides/${rideId}/transition`, {
        method: "POST",
        body: JSON.stringify({ to_state: step }),
      });
    }
    await loadOps();
  } catch (err) {
    alert(err.message);
  }
});

$("#btn-new-vehicle").addEventListener("click", () => fillVehicleForm(null));
$("#fleet-table").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-edit]");
  if (!btn) return;
  const vehicle = state.fleet.find((v) => v.id === btn.dataset.edit);
  fillVehicleForm(vehicle);
});

$("#vehicle-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const form = e.target;
  const payload = Object.fromEntries(new FormData(form).entries());
  ["year", "monthly_lease_usd", "monthly_mileage_cap", "miles_used_this_month", "odometer_miles", "current_lat", "current_lng"].forEach((k) => {
    payload[k] = Number(payload[k]);
  });
  payload.overage_per_mile_usd = Number(payload.overage_per_mile_usd || 0.45);
  payload.inspection_expires_epoch_s = payload.inspection_expires_epoch_s
    ? Number(payload.inspection_expires_epoch_s)
    : null;
  payload.maintenance_status = payload.availability === "MAINTENANCE" ? "IN_SHOP" : (payload.maintenance_status || "CURRENT");
  try {
    if (payload.id) {
      await api(`/api/fleet/${payload.id}`, { method: "PUT", body: JSON.stringify(payload) });
    } else {
      delete payload.id;
      await api("/api/fleet", { method: "POST", body: JSON.stringify(payload) });
    }
    $("#fleet-status").textContent = "Vehicle saved to the leased fleet registry.";
    const savedId = payload.id;
    await loadFleet();
    const saved = state.fleet.find((v) => v.id === savedId) || state.fleet.find((v) => v.plate === payload.plate);
    if (saved) fillVehicleForm(saved);
  } catch (err) {
    $("#fleet-status").textContent = err.message;
  }
});

boot().catch((err) => {
  $("#booking-status").textContent = err.message;
});

setInterval(() => {
  if (state.trackedRideId && $("#view-book").classList.contains("active")) {
    trackRide(state.trackedRideId).catch(() => {});
  }
  if ($("#view-dispatch").classList.contains("active")) {
    loadOps().catch(() => {});
  }
}, 8000);
