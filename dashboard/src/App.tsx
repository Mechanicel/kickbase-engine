import { useCallback, useEffect, useState } from "react";
import { ApiError, api, type Me } from "./api";
import Dashboard from "./Dashboard";
import Login from "./Login";

export default function App() {
  const [me, setMe] = useState<Me | null>(null);
  const [loading, setLoading] = useState(true);

  const refresh = useCallback(async () => {
    try {
      setMe(await api.me());
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) console.error(e);
      setMe(null);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  if (loading) return <p className="muted center">Loading…</p>;
  if (!me) return <Login onLoggedIn={refresh} />;
  return (
    <Dashboard
      me={me}
      onLogout={async () => {
        await api.logout();
        setMe(null);
      }}
    />
  );
}
