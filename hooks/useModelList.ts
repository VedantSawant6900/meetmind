"use client";

import { useEffect, useState } from "react";
import type { ModelList } from "../lib/client-types";

const OFFLINE_RETRY_MS = 5_000;

async function fetchModelList(): Promise<ModelList | "offline"> {
  try {
    const response = await fetch("/api/config");
    return response.ok ? ((await response.json()) as ModelList) : "offline";
  } catch {
    return "offline";
  }
}

// The models the backend offers. Null while loading, "offline" while the backend cannot be reached.
export function useModelList() {
  const [modelList, setModelList] = useState<ModelList | "offline" | null>(null);
  const offline = modelList === "offline";

  useEffect(() => {
    let cancelled = false;

    const load = async () => {
      const list = await fetchModelList();

      if (!cancelled) {
        setModelList(list);
      }
    };

    void load();
    // backend/.env may have changed while the user was in another window.
    window.addEventListener("focus", load);
    const timer = offline ? window.setInterval(load, OFFLINE_RETRY_MS) : undefined;

    return () => {
      cancelled = true;
      window.removeEventListener("focus", load);
      window.clearInterval(timer);
    };
  }, [offline]);

  return modelList;
}
