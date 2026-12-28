type Items = { items: unknown[] } | null;

/**
 * 教練頁要不要顯示（#472）。API 的 `has_page` 是準的（球隊頁的連結用同一個判斷）；
 * 部署期間可能遇到還沒有這一欄的舊 API，這時沿用原本的條件：四項來源任一有資料。
 */
export function coachPageAvailable(coach: {
  has_page?: boolean; roles: unknown[]; manager_eras: unknown[];
  staff_championships?: Items; farm_championships?: Items;
}): boolean {
  return coach.has_page ?? [coach.roles, coach.manager_eras, coach.staff_championships?.items, coach.farm_championships?.items]
    .some((s) => !!s?.length);
}
