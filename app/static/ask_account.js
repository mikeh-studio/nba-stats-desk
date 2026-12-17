import { privateSpaces } from "./workspaces.js";
import {createFollowing} from "./following.js";
import {clearMetricDrawer} from "./metric_drawer.js";

const FIREBASE_CDN = "https://www.gstatic.com/firebasejs/13.4.0";

async function loadGoogleSignIn(config) {
  const [{initializeApp}, sdk] = await Promise.all([
    import(`${FIREBASE_CDN}/firebase-app.js`),
    import(`${FIREBASE_CDN}/firebase-auth.js`),
  ]);
  const app = initializeApp(config);
  const auth = sdk.initializeAuth(app, {
    persistence: sdk.inMemoryPersistence,
    popupRedirectResolver: sdk.browserPopupRedirectResolver,
  });
  await auth.authStateReady();
  return async () => {
    const provider = new sdk.GoogleAuthProvider();
    provider.setCustomParameters({prompt: "select_account"});
    try {
      const {user} = await sdk.signInWithPopup(auth, provider);
      return await user.getIdToken();
    } finally {
      await sdk.signOut(auth);
    }
  };
}

async function accountRequest(path, {method = "GET", body, uid, timeout = 15000} = {}) {
  const headers = {};
  if (uid) headers["X-Ask-Account"] = uid;
  if (method !== "GET") headers["X-Requested-With"] = "NBA Stats Desk";
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method,
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    credentials: "same-origin",
    cache: "no-store",
    signal: AbortSignal.timeout(timeout),
  });
  if (!response.ok) {
    const failure = await response.json().catch(() => null);
    throw Object.assign(new Error("Account request failed"), {
      status: response.status,
      taskFailed: response.headers.get("X-Workspace-Task") === "failed",
      detail: failure?.detail,
    });
  }
  return response.status === 204 ? null : response.json();
}

export function createAskAccount(onChange = () => {}) {
  const root = document.querySelector(".ask-desk");
  const interrupted = document.querySelector("[data-account-interrupted]");
  const trigger = root?.querySelector("[data-ask-account]");
  const dialog = root?.querySelector("[data-account-dialog]");
  const note = dialog?.querySelector("[data-account-note]");
  const status = dialog?.querySelector("[data-account-status]");
  const guestPanel = dialog?.querySelector("[data-account-guest]");
  const userPanel = dialog?.querySelector("[data-account-user]");
  const googleButton = dialog?.querySelector("[data-account-google]");
  const logoutButton = dialog?.querySelector("[data-account-logout]");
  const logoutAll = dialog?.querySelector("[data-account-logout-all]");
  let state = null;
  let version = 0;
  let checking = null;
  let pending = null;
  let signingInForSave = false;
  let mutation = false;
  let refreshAfterMutation = false;
  let dialogVersion = 0;
  let googleReady = null;
  let channel = null;

  const clearSpaces = privateSpaces(dialog?.querySelector("[data-private-space]"), savedRequest);
  const following = createFollowing((path, options) =>
    accountRequest(path, {...options, uid: state.user.uid}), refresh);

  function renderDialog() {
    if (!dialog) return;
    trigger.hidden = !state?.enabled;
    trigger.textContent = state?.user ? "Account" : "Sign in";
    guestPanel.hidden = Boolean(state?.user);
    userPanel.hidden = !state?.user;
    dialog.querySelector("[data-account-name]").textContent = state?.user?.name || "";
    dialog.querySelector("[data-account-email]").textContent = state?.user?.email || "";
    note.textContent = state?.user ? "Saved items and followed players are private to this account."
      : signingInForSave ? "Sign in to finish saving this item."
      : "Sign in to save chats and follow players across devices. Your browser list stays separate.";
    logoutButton.disabled = logoutAll.disabled = mutation;
  }

  function suspendWorkspace(showRetry) {
    clearSpaces();
    following.setAccount(null);
    if (!root) return;
    clearMetricDrawer();
    cancelDialog();
    root.querySelector("[data-chat-rename]")?.close();
    root.classList.add("ask-account-rechecking");
    root.inert = true;
    if (interrupted) interrupted.hidden = !showRetry;
  }

  function applyState(next, preserve = false) {
    const previousScope = state?.user?.uid ?? (state ? "@guest" : null);
    const currentScope = next?.user?.uid ?? (next ? "@guest" : null);
    const availabilityChanged = state?.enabled !== next?.enabled;
    if (previousScope !== currentScope) clearSpaces();
    state = next;
    following.setAccount(next);
    if (!mutation && previousScope !== currentScope && dialog?.open) cancelDialog();
    if (state?.enabled && !channel && "BroadcastChannel" in window) {
      channel = new BroadcastChannel("nba-stats-desk-account");
      channel.addEventListener("message", () => {
        if (mutation) {
          refreshAfterMutation = true;
          return;
        }
        // A stale tab may have signed in as the same user. Hide private
        // work until the identity is verified without discarding it first.
        suspendWorkspace(false);
        version += 1;
        refresh();
      });
    }
    renderDialog();
    if (previousScope !== currentScope) onChange(preserve);
    else if (availabilityChanged) onChange(true);
    if (interrupted) interrupted.hidden = true;
    if (root) {
      root.inert = false;
      root.classList.remove("ask-account-rechecking");
    }
  }

  function refresh() {
    if (mutation) {
      // A cached page may return while login or logout is still settling.
      refreshAfterMutation = true;
      return;
    }
    if (checking?.version === version) return checking.promise;
    const current = ++version;
    const promise = accountRequest("/api/account", {timeout: 4000}).catch(error => {
      const disabled = error.status === 404 ||
        error.status === 403 && error.detail === "Operation is outside the runtime policy.";
      return disabled ? {enabled: false} : null;
    }).then(next => {
      if (current !== version) return;
      // A failed identity check cannot establish logout. Keep unsaved work
      // in memory and inaccessible until we know which account owns this tab.
      if (!next && state?.user) {
        suspendWorkspace(true);
        return;
      }
      // A guest can keep using browser history during an outage. Leave
      // enabled unset on first load so a later focus retries the check.
      applyState(next ?? state ?? {user: null});
    }).finally(() => {
      if (checking?.version === current) checking = null;
    });
    checking = {version: current, promise};
    return promise;
  }

  function cancelDialog() {
    dialogVersion += 1;
    pending = null;
    signingInForSave = false;
    if (dialog?.open) dialog.close();
  }

  async function prepareGoogle() {
    if (!state?.firebase) return;
    googleButton.disabled = true;
    const current = dialogVersion;
    try {
      googleReady ||= loadGoogleSignIn(state.firebase);
      await googleReady;
    } catch {
      googleReady = null;
      if (current === dialogVersion) {
        status.textContent = "Google Sign-In could not load. Close this window and try again.";
      }
      return;
    }
    if (current === dialogVersion) googleButton.disabled = false;
  }

  function open(resume = null, forSave = false) {
    if (!state?.enabled) return;
    pending = resume;
    signingInForSave = forSave;
    dialogVersion += 1;
    status.textContent = "";
    renderDialog();
    if (!dialog.open) dialog.showModal();
    if (!state.user) prepareGoogle();
  }

  async function signIn() {
    if (!googleReady || mutation) return;
    const getToken = await googleReady;
    const currentDialog = dialogVersion;
    const resume = pending;
    const resumeGuestSave = signingInForSave && state && !state.user;
    version += 1;
    mutation = true;
    googleButton.disabled = true;
    status.textContent = "Waiting for Google Sign-In…";
    try {
      const idToken = await getToken();
      if (currentDialog !== dialogVersion || !dialog.open) return;
      const next = await accountRequest("/api/account/login", {
        method: "POST",
        body: {id_token: idToken},
      });
      if (!next?.user) throw new Error("No account session");
      const complete = currentDialog === dialogVersion && dialog.open;
      applyState(next, Boolean(resumeGuestSave && complete));
      channel?.postMessage("changed");
      cancelDialog();
      if (complete) await resume?.();
    } catch {
      if (currentDialog === dialogVersion) {
        status.textContent = "Sign-in did not complete. Try again.";
      }
    } finally {
      mutation = false;
      googleButton.disabled = false;
      renderDialog();
      if (refreshAfterMutation) {
        refreshAfterMutation = false;
        refresh();
      }
    }
  }

  async function signOut(allDevices) {
    if (mutation || !state?.user) return;
    const uid = state.user.uid;
    version += 1;
    mutation = true;
    renderDialog();
    status.textContent = "Signing out…";
    try {
      applyState(await accountRequest("/api/account/logout", {
        method: "POST",
        body: {all_devices: allDevices},
        uid,
      }));
      channel?.postMessage("changed");
      cancelDialog();
    } catch (error) {
      status.textContent = "Couldn’t sign out. Try again.";
      if (error.status === 401 || error.status === 409) {
        mutation = false;
        cancelDialog();
        applyState(null);
        await refresh();
      }
    } finally {
      mutation = false;
      renderDialog();
      if (refreshAfterMutation) {
        refreshAfterMutation = false;
        refresh();
      }
    }
  }

  async function savedRequest(path, options) {
    if (!state?.user) throw Object.assign(new Error("Sign-in required"), {status: 401});
    const uid = state.user.uid;
    try {
      return await accountRequest(path, {...options, uid});
    } catch (error) {
      const workspaceConflict = path.startsWith("/api/workspaces") &&
        error.status === 409 && !error.detail?.startsWith("Your signed-in account changed");
      if (uid === state?.user?.uid && !workspaceConflict && (error.status === 401 || error.status === 409)) {
        // A Save resumed from the login response can also race another tab.
        applyState(null);
        if (mutation) refreshAfterMutation = true;
        else refresh();
      }
      throw error;
    }
  }

  trigger?.addEventListener("click", () => open());
  googleButton?.addEventListener("click", signIn);
  logoutButton?.addEventListener("click", () => signOut(false));
  logoutAll?.addEventListener("click", () => signOut(true));
  dialog?.addEventListener("close", () => {
    clearSpaces();
    if (!dialog.open) {
      dialogVersion += 1;
      pending = null;
      signingInForSave = false;
    }
  });
  window.addEventListener("focus", () => {
    if (state?.enabled !== false) refresh();
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible" && state?.enabled !== false) refresh();
  });
  window.addEventListener("pagehide", () => {
    if (state?.enabled) {
      version += 1;
      suspendWorkspace(false);
    }
  });
  window.addEventListener("pageshow", async (event) => {
    if (event.persisted) {
      version += 1;
      await refresh();
    }
  });
  interrupted?.querySelector("[data-account-retry]")?.addEventListener("click", refresh);

  return {
    refresh,
    open,
    savedRequest,
    isEnabled: () => Boolean(state?.enabled),
    isSignedIn: () => Boolean(state?.user),
    allowsGuestStorage: () => Boolean(state) && !state.user,
    expectedIdentity: () => state?.user?.uid || "@guest",
  };
}
