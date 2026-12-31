type Filters = {
  api_document_id?: number; requirement_document_id?: number;
  requirement_id?: number; requirement_ids?: number[];
  test_point_id?: number; test_point_ids?: number[]; case_ids?: number[];
};
export type ExportRange = { label:string; value:string; ids?:number[] };

/** Derive the confirmation from the same request as the preview. Preserve intersections and input order. */
export function exportRanges(filters: Filters, title?:string) {
  const rows: ExportRange[] = [];
  function group(label:string, ids?:number[]) {
    if (!ids?.length) return;
    if (ids.length <= 4) rows.push({label, value:ids.join("、")});
    else rows.push({label, value:ids.length + " 个编号", ids});
  }
  if (filters.api_document_id) rows.push({label:"接口文档", value:String(filters.api_document_id)});
  if (filters.requirement_document_id) rows.push({label:"需求文档", value:String(filters.requirement_document_id)});
  if (filters.requirement_id) rows.push({label:"来源需求", value:filters.requirement_id + (title ? " · " + title : "")});
  group("需求",filters.requirement_ids);
  if (filters.test_point_id) rows.push({label:"测试点", value:String(filters.test_point_id)});
  group("测试点",filters.test_point_ids);
  group("勾选用例",filters.case_ids);
  return rows;
}
