// 歷年教練團（#472）：只在所選年度早於當季時出現；當季的教練團在「現役陣容」（官網名單）。
import Link from "next/link";
import { SectionTitle, Tag } from "@/components/postmark";
import { Card, EmptyState, ENTITY_LINK, InfoDot, SourceUnavailable } from "@/components/ui";
import type { TeamStaffResponse } from "@/lib/api";

type Person = TeamStaffResponse["items"][number];
type Role = Person["roles"][number];

/** 個人經歷的職稱原文已含層級；人工名單（沒有任期）的層級是分開的欄位，所以補在前面。 */
function roleText(r: Role): string {
  const title = r.title ?? "職稱未註明";
  return r.period == null && r.level ? `${r.level}・${title}` : title;
}

function personHref(p: Person): string | null {
  if (p.player_id) return `/players/${p.player_id}`;
  return p.coach_page ? `/people/coach/${encodeURIComponent(p.name)}` : null;
}

function StaffGrid({ label, people }: { label: string; people: Person[] }) {
  if (people.length === 0) return null;
  return (
    <div>
      <SectionTitle as="h3" size="sm">{label}（{people.length}）</SectionTitle>
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3 lg:grid-cols-4">
        {people.map((p, n) => {
          const href = personHref(p);
          return (
            <Card key={p.player_id ?? `${p.name}-${n}`} className="min-w-0 p-3">
              <div className="flex flex-wrap items-center gap-1.5 font-medium text-ink">
                {href ? <Link href={href} className={ENTITY_LINK}>{p.name}</Link> : p.name}
                {p.needs_review && <Tag>待查</Tag>}
              </div>
              <ul className="mt-1.5 space-y-1">
                {p.roles.map((r, i) => (
                  <li key={i} className="text-xs leading-snug">
                    <div className="text-ink">{roleText(r)}</div>
                    <div className="text-muted">{r.period ?? "任期未註明"}</div>
                  </li>
                ))}
              </ul>
            </Card>
          );
        })}
      </div>
    </div>
  );
}

export function TeamStaffSection({ data, year }: { data: TeamStaffResponse | null; year: number }) {
  const people = data?.items ?? [];
  const farmOnly = (p: Person) => p.roles.every((r) => r.level === "二軍");
  return (
    <section>
      <SectionTitle
        dot={people.length > 0 ? <InfoDot kind="limited" label="教練團說明" content={[
          "名單由台灣棒球維基館各人條目的經歷拼成，可能漏人；冠軍隊另用人工整理的名單補人。",
          "資料查得到任期、且當年曾在任的都會列出，請看任期。",
          "職稱沒寫一軍或二軍，是來源沒有註明。",
        ]} /> : undefined}
        cue={people.length > 0 ? ["維基資料", data?.as_of && `到 ${data.as_of.slice(0, 7)}`, "可能不全"].filter(Boolean).join("・") : undefined}
      >教練團</SectionTitle>
      {!data ? <SourceUnavailable label="教練團" />
        : people.length === 0 ? <EmptyState>{`沒有 ${year} 年的教練團資料。`}</EmptyState> : (
          <div className="space-y-4">
            <StaffGrid label="一軍與未註明層級" people={people.filter((p) => !farmOnly(p))} />
            <StaffGrid label="二軍" people={people.filter(farmOnly)} />
          </div>
        )}
    </section>
  );
}
