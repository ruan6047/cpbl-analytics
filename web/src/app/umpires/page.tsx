"use client";

import Link from "next/link";

// 裁判索引（中性）：本季主審執法場次與逐球追蹤覆蓋，進入個人紀錄。
// ⚠️ NO-GO 邊界（PRODUCT_UX_BLUEPRINT §5.12；ML-UMP1／2 研究）：方向性裁判產品不成立
// （代理帶邊界稍動即全面翻轉）。本頁刻意**無排行、無準確率、無偏隊/送分/勝負影響**；
// 依執法場次排序＝工作量索引（非優劣）。單場好球帶判決分布為描述性視覺化，改置於賽事
// 詳情頁（主審判決 tab），本頁不重複。改名為「代理帶一致率」等仍屬 NO-GO，不採用。
import { useEffect, useState } from "react";
import { clientGet } from "@/lib/client";
import { DataTable, type Column } from "@/components/table";
import { ENTITY_LINK, InfoDot, Skeleton, EmptyState } from "@/components/ui";

type Index = {
  season: number;
  kind_code: string;
  items: { umpire: string; games: number; tracked_games: number }[];
};

export default function UmpiresPage() {
  const [data, setData] = useState<Index | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    clientGet<Index>("/api/v1/umpires")
      .then((d) => setData(d))
      .catch(() => setError(true));
  }, []);

  const cols: Column<Index["items"][number]>[] = [
    {
      header: "主審", nowrap: true, className: "font-sans",
      cell: (u) => (
        <Link href={`/people/umpire/${encodeURIComponent(u.umpire)}`} className={ENTITY_LINK}>
          {u.umpire}
        </Link>
      ),
    },
    { header: "執法場次", cell: (u) => u.games, align: "right" },
    {
      header: "逐球追蹤", align: "right",
      cell: (u) => (
        u.tracked_games > 0
          ? <span className="tabular-nums">{u.tracked_games} 場</span>
          : <span className="text-faint">無</span>
      ),
    },
  ];

  return (
    <div>
      <header className="mb-6 flex items-center gap-2">
        <h1 className="text-[24px] font-bold leading-tight tracking-[0.04em] text-ink md:text-[26px]">裁判索引</h1>
        <InfoDot label="裁判索引說明" content={["依執法場次排序，不是優劣排行。", "有些球場沒有設備，逐球追蹤場次會比較少。"]} />
      </header>

      {error ? (
        <EmptyState>裁判索引載入失敗，請稍後再試。</EmptyState>
      ) : data === null ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : (
        <DataTable
          columns={cols}
          rows={data.items}
          rowKey={(u) => u.umpire}
          dense
          emptyText="本季尚無主審執法紀錄。"
        />
      )}
    </div>
  );
}
