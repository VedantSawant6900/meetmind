import { modelApiUrl } from "../../../lib/model-api";
import { BACKEND_OFFLINE_MESSAGE } from "../../../lib/model-list";

export const runtime = "nodejs";

export async function GET() {
  try {
    const response = await fetch(modelApiUrl("/models"), { cache: "no-store" });

    if (response.ok) {
      return Response.json(await response.json());
    }
  } catch {
    // Reported below.
  }

  return Response.json({ error: BACKEND_OFFLINE_MESSAGE }, { status: 503 });
}
