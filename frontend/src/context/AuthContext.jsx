import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";

import {
  loginUser,
  getCurrentSession,
  logoutUser,
  setUnauthorizedHandler,
} from "../services/api";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  // Ask the backend whether the cookie session is still valid.
  const verifySession = useCallback(async () => {
    try {
      const data = await getCurrentSession();
      setUser(data.success && data.logged_in ? data.user : null);
    } catch (error) {
      if (error.status !== 401) {
        console.error("Session check failed:", error);
      }
      setUser(null);
    }
  }, []);

  // Restore the login session once when the application starts.
  useEffect(() => {
    let isMounted = true;

    verifySession().finally(() => {
      if (isMounted) setLoading(false);
    });

    return () => {
      isMounted = false;
    };
  }, [verifySession]);

  // Any API call that comes back "401 Unauthorized" means the session has
  // ended, so clear the user. <Protected> then redirects to /login.
  useEffect(() => {
    setUnauthorizedHandler(() => setUser(null));
    return () => setUnauthorizedHandler(null);
  }, []);

  // BACK-BUTTON PROTECTION
  // After logout, the browser may restore an old copy of a protected page
  // from its back/forward cache. When a page is restored this way, or when
  // the tab becomes visible again, re-check the session with the server.
  useEffect(() => {
    function onPageShow(event) {
      if (event.persisted) verifySession();
    }
    function onVisible() {
      if (document.visibilityState === "visible") verifySession();
    }

    window.addEventListener("pageshow", onPageShow);
    document.addEventListener("visibilitychange", onVisible);

    return () => {
      window.removeEventListener("pageshow", onPageShow);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [verifySession]);

  async function login(email, password) {
    const data = await loginUser(email, password);

    if (!data.success || !data.user) {
      throw new Error(data.message || "Login failed.");
    }

    setUser(data.user);
    return data;
  }

  // The backend clears the Flask session cookie. React state is cleared in
  // `finally`, so the user is signed out of the interface even if the
  // request fails. The caller then redirects to /login.
  async function logout() {
    try {
      return await logoutUser();
    } finally {
      setUser(null);
    }
  }

  const value = {
    user,
    loading,
    isAuthenticated: Boolean(user),
    login,
    logout,
  };

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);

  if (!context) {
    throw new Error("useAuth must be used inside AuthProvider");
  }

  return context;
}
