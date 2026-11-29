// -----------------------------------------------------------------------------
// API base URL
// -----------------------------------------------------------------------------
// IMPORTANT: browsers store cookies per host name. "localhost" and "127.0.0.1"
// are DIFFERENT hosts, so a login made through one is not sent to the other.
// That mismatch was the cause of "Authentication required" on some pages.
// Every page must therefore use this single constant.
//
// By default the API host follows the host the frontend was opened from.
// To override it, create frontend/.env with:
//   VITE_API_BASE_URL=http://localhost:5000/api
export const API_BASE_URL =
  import.meta.env.VITE_API_BASE_URL ||
  `http://${window.location.hostname}:5000/api`;

// The AuthContext registers a function here. It is called whenever ANY
// protected request is answered with 401 (session expired / logged out), so
// the user is returned to the login page automatically.
let unauthorizedHandler = null;

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler;
}

function notifyUnauthorized(url, response) {
  if (response.status !== 401 || !unauthorizedHandler) return;
  // Wrong-password responses from /login must not trigger a redirect.
  if (/\/(login|register|logout)(\?|$)/.test(url)) return;
  unauthorizedHandler();
}

// Send requests to the Flask backend and preserve login sessions.
export async function apiFetch(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    credentials: "include",
  });
  notifyUnauthorized(url, response);
  return response;
}

// Common API request function.
export async function apiRequest(endpoint, options = {}) {
  const url = endpoint.startsWith("http")
    ? endpoint
    : `${API_BASE_URL}${endpoint.startsWith("/") ? "" : "/"}${endpoint}`;

  const response = await apiFetch(url, {
    ...options,
    headers: {
      ...(options.body ? { "Content-Type": "application/json" } : {}),
      ...options.headers,
    },
  });

  const responseText = await response.text();
  let data = {};

  if (responseText) {
    try {
      data = JSON.parse(responseText);
    } catch {
      throw new Error("The server returned an invalid response.");
    }
  }

  if (!response.ok) {
    const error = new Error(
      data.message || `Request failed with status ${response.status}.`
    );

    error.status = response.status;
    error.data = data;

    throw error;
  }

  return data;
}

export function loginUser(email, password) {
  return apiRequest("/login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function getCurrentSession() {
  return apiRequest("/session");
}

export function logoutUser() {
  return apiRequest("/logout", {
    method: "POST",
  });
}
