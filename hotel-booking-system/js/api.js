// Use the server this page came from (works on any port or address, e.g. http://192.168.1.15:8000/).
// Only when the page is opened as a plain file, or from VS Code Live Server, look for the backend on this computer.
const API_BASE = window.API_BASE !== undefined
  ? window.API_BASE
  : (location.protocol === "file:" || location.port === "5500" || location.port === "5501"
    ? "http://localhost:8000"
    : "");

let backendOnline = false;

// Booking and payment rules. The server is the boss: these are replaced with its answer when it is reachable.
const policies = {
  maxNights: 5,
  holdMinutes: 15,
  depositPercent: 50,
  methods: [{ name: "GCash" }, { name: "Maya" }, { name: "Bank Transfer" }],
};

/* ---------- Low-level request helper ---------- */
async function apiRequest(method, path, body, timeoutMs = 8000) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const options = { method, headers: {}, signal: controller.signal };
  if (body !== undefined) {
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }

  try {
    const response = await fetch(API_BASE + path, options);
    let data = null;
    try { data = await response.json(); } catch (e) { /* empty body */ }
    if (!response.ok) {
      const error = new Error((data && data.error) || `Request failed (${response.status})`);
      error.status = response.status;
      throw error;
    }
    return data;
  } finally {
    clearTimeout(timer);
  }
}

const apiGet = (path) => apiRequest("GET", path);
const apiPost = (path, body) => apiRequest("POST", path, body);

/* ---------- Helpers to shape server data for the UI ---------- */
function typeImageKey(typeName) {
  return String(typeName || "").split(" ")[0].toLowerCase();   // "Deluxe Room" -> "deluxe"
}

// Room photos are chosen by room type (see IMG in rooms.js)
function enrichRoom(room) {
  const type = mockRoomTypes.find((t) => t.id === room.roomTypeId);
  return { ...room, image: IMG[typeImageKey(type && type.name)] || IMG.deluxe };
}

function replaceContents(target, items) {
  target.splice(0, target.length, ...items);
}

/* ---------- Load the public data from the backend ---------- */
async function loadAllData() {
  try {
    await apiRequest("GET", "/api/health", undefined, 6000);
  } catch (e) {
    backendOnline = false;
    return false;
  }

  try {
    const [types, bands, facilities, rooms, serverPolicies] = await Promise.all([
      apiGet("/api/room-types"),
      apiGet("/api/price-bands"),
      apiGet("/api/facilities"),
      apiGet("/api/rooms"),
      apiGet("/api/policies"),
    ]);
    Object.assign(policies, serverPolicies);

    replaceContents(mockRoomTypes, types.map((t) => ({ ...t, image: IMG[typeImageKey(t.name)] || IMG.deluxe })));
    replaceContents(mockPriceBands, bands);
    replaceContents(mockFacilities, facilities);
    replaceContents(mockRooms, rooms.map(enrichRoom));

    backendOnline = true;
    return true;
  } catch (e) {
    console.error("Could not load data from the backend:", e);
    backendOnline = false;
    return false;
  }
}
