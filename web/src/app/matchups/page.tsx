import { Suspense } from "react";
import { TableSkeleton } from "@/components/ui";
import { FALLBACK_SEASON } from "@/components/matchups/controls";
import { api } from "@/lib/api";
import { settle } from "@/lib/fetch-result";
import { seasonScope } from "@/lib/season-scope";
import MatchupsClient from "./matchups-client";

export const metadata = { title: "投打對決" };

// 本季要在請求當下向 API 取得，⛔ 不可預渲染成 build 當時的年份（#490）。
export const dynamic = "force-dynamic";

// 查詢狀態全在 URL（deep-link）；useSearchParams 需 Suspense 邊界。
export default async function MatchupsPage() {
  const { currentYear } = seasonScope(await settle(api.seasons("A")), undefined);
  return (
    <Suspense fallback={<TableSkeleton rows={6} cols={5} />}>
      <MatchupsClient currentSeason={currentYear ?? FALLBACK_SEASON} seasonKnown={currentYear != null} />
    </Suspense>
  );
}
