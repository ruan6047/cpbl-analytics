import { Card, dotNotes, InfoDot, TeamLogo } from "@/components/ui";
import {
  shortDate,
  type PlayoffsWatch,
  type WatchTeam,
} from "@/lib/playoffs-watch";
import { asOfText } from "@/lib/playoffs-series-view";
import { teamShortName } from "@/lib/postseason-journey";
import { PitcherLoadRow } from "./watch-load-strip";

export function WatchSection({ data }: { data: PlayoffsWatch | null }) {
  return (
    <section aria-labelledby="watch-heading" className="space-y-4">
      <h2 id="watch-heading" className="sr-only">觀戰重點</h2>
      {data == null ? (
        <p role="status" className="card p-3 text-sm text-muted">
          第 4 區資料暫時無法讀取，其他區不受影響。
        </p>
      ) : data.status !== "ok" ? (
        <p role="status" className="card p-3 text-sm text-muted">
          {data.text ?? "目前沒有可呈現的觀戰重點。"}
        </p>
      ) : (
        <>
          <Starters data={data} />
          <Bullpen data={data} />
        </>
      )}
    </section>
  );
}

// —— 官方先發投手 ——————————————————————————————————————————————————

function Starters({ data }: { data: PlayoffsWatch }) {
  if (!data.starters?.length) return null;
  return (
    <div className="space-y-2">
      <h3 className="text-sm font-bold text-ink">官方先發投手</h3>
      <ul className="grid gap-2.5 sm:grid-cols-2">
        {data.starters.map((s) => (
          <li key={s.team_code} data-starter-status={s.status}
            className="card flex min-w-0 items-center justify-between gap-2 px-3.5 py-2.5">
            <span className="flex items-center gap-1.5 text-sm font-bold text-ink">
              <TeamLogo code={s.team_code} name={teamShortName(s.team_code)} size={20} decorative />
              {teamShortName(s.team_code)}
            </span>
            <span className={s.status === "announced" && s.name
              ? "break-words text-base font-bold text-ink" : "break-words text-sm text-muted"}>
              {s.text}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// —— 4A：牛棚近期使用負荷 ——————————————————————————————————————————————

/** 哪一天哪一隊的投球資料不完整；詳細原因在每位投手的燈號提示。 */
function bullpenLimits(data: PlayoffsWatch): string[] {
  return data.teams.filter((t) => t.roster_status === "submitted").flatMap((t) => {
    const gaps = t.days.filter((d) => !d.complete).map((d) => shortDate(d.date));
    return gaps.length ? [`${gaps.join("、")} ${teamShortName(t.team_code)}的投球資料不完整。`] : [];
  });
}

function Bullpen({ data }: { data: PlayoffsWatch }) {
  const asOf = asOfText(data.as_of);
  const scaleMax = Math.max(0, ...data.teams.flatMap((t) => t.pitchers.flatMap((p) => p.load.days.map((d) => d.pitches))));
  return (
    <div className="space-y-2.5">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
        <h3 className="text-sm font-bold text-ink">牛棚近期使用負荷</h3>
        <InfoDot label="牛棚負荷說明" {...dotNotes([
          `只描述球數和出賽日，不代表身體狀況或今天能不能投。${
            data.teams.some((t) => t.roster_status === "submitted") ? "角色由本站標註。" : ""}`,
          /proposed/.test(data.policy_version) && "燈號門檻是本站建議值，還沒用歷史資料校準。",
        ], bullpenLimits(data))} />
        {asOf ? <span className="ml-auto text-xs text-muted tabular-nums">{asOf}</span> : null}
      </div>
      <div className="grid gap-3 lg:grid-cols-2">
        {data.teams.map((t) => <TeamLoad key={t.team_code} team={t} scaleMax={scaleMax} />)}
      </div>
    </div>
  );
}

function TeamLoad({ team, scaleMax }: { team: WatchTeam; scaleMax: number }) {
  const shown = team.pitchers.filter((p) => p.default_visible);
  const others = team.pitchers.filter((p) => !p.default_visible);
  return (
    <Card padding="p-3.5" className="min-w-0">
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 border-b border-line pb-2">
        <TeamLogo code={team.team_code} name={teamShortName(team.team_code)} size={20} decorative />
        <h4 className="text-sm font-bold text-ink">{teamShortName(team.team_code)}</h4>
      </div>
      {team.roster_status !== "submitted" ? (
        <p role="status" className="mt-2 text-sm text-muted">{team.roster_text}；不以出賽紀錄代替名單。</p>
      ) : (
        <>
          {shown.length ? (
            <ul className="mt-1 divide-y divide-line">{shown.map((p) => <PitcherLoadRow key={p.player_id} p={p} scaleMax={scaleMax} />)}</ul>
          ) : <p className="mt-2 text-sm text-muted">名單中沒有標記為終結、勝利組或長中繼的投手。</p>}
          {others.length ? (
            <details className="mt-2 border-t border-line pt-1">
              <summary className="flex min-h-9 cursor-pointer items-center text-xs font-semibold text-accent">
                其他投手（{others.length}）
              </summary>
              <ul className="divide-y divide-line">{others.map((p) => <PitcherLoadRow key={p.player_id} p={p} scaleMax={scaleMax} />)}</ul>
            </details>
          ) : null}
        </>
      )}
    </Card>
  );
}

export default WatchSection;
