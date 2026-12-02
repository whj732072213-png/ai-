# 证据：同名文档上传导致跨项目"劫持"（P0 候选）

- 时间：2026-12-02 20:28:44 ~ 20:28:45（Asia/Shanghai）
- 实例：隔离实例 `127.0.0.1:8010`，数据库 `backend/storage/e2e-acceptance-20261202.db`（生产库快照副本）
- 操作：在项目 `E2E验收-人资-20261202`（id=3，新建、0 文档）通过"文档中心"页面上传
  `人力资源数字化平台产品需求文档V1.3.docx`（66,199 B，SHA-256 `ccb53f...a60a8`）
- 页面表现：提示"上传成功"；列表出现 **ID=8、版本=2、上传时间 2026-12-01 23:10:45** 的旧文档，而不是新文档。

## 上传前（快照原始状态）

| 字段 | 值 |
|---|---|
| document.id | 8 |
| document.project_id | **1（示例-人资）** |
| document.version | 1 |
| 已有关联需求 | 2100 条（project_id=1） |
| 已有关联测试点 | 41 条（project_id=1） |

## 上传后（实际状态）

| 字段 | 值 |
|---|---|
| document.id | 8（未新建） |
| document.project_id | **3（E2E验收-人资-20261202）** |
| document.version | 2 |
| 需求/测试点 project_id | 仍为 **1**（未随文档迁移） |
| DocumentVersion | 出现 **3 条**：v1、v2（12-01 16:29）、v2（12-02 12:28，本次新建）→ 版本号重复 |

## 关键查询输出

```
doc8 {'id': 8, 'project_id': 3, 'name': '人力资源数字化平台产品需求文档V1.3.docx', 'version': 2, ...}
versions [{'id': 8, 'document_id': 8, 'version': 1, ...},
          {'id': 9, 'document_id': 8, 'version': 2, ...},
          {'id': 10, 'document_id': 8, 'version': 2, ...}]
req project dist [{'project_id': 1, 'c': 2100}]
point project dist [{'project_id': 1, 'c': 41}]
```

## 初步定位（代码只读，未修改）

`app/ingest/service.py::ingest_document`：

1. 先按 `content_hash + project_id` 查已有文档（本次不命中，因为旧文档在项目 1）；
2. 随后按 **`name + doc_type` 全局查询**（未带 `project_id`）：
   ```python
   logical = db.execute(
       select(Document).where(
           Document.name == filename,
           Document.doc_type == doc_type,
           Document.deleted_at.is_(None),
       ).order_by(Document.id.desc())
   ).scalars().first()
   ```
3. 命中后走"同文档新版本"分支，并执行：
   ```python
   if project_id is not None:
       logical.project_id = project_id
   ```
   → 旧项目的文档被移动到新项目，旧项目的需求/测试点/用例仍指向该项目 1，关联断裂。
4. `version = (logical.version or 1) + 1` 未检查 `DocumentVersion` 中已存在的最大版本号，导致重复版本号。

## 影响

- 跨项目数据污染：项目 1 的文档被移走，项目 3 出现历史文档；统计、追溯、权限隔离全部失真。
- 需求/测试点/用例的 `project_id` 与文档 `project_id` 不一致，列表按项目过滤时出现"文档有、需求无"。
- 同名不同内容上传时，可能把旧文档直接覆盖为新内容并移动项目，造成历史数据不可追溯。
- 用户无法区分"上传成功"与"复用了其他项目的旧文档"。

## 复现性

- 稳定复现：只要目标项目内不存在相同内容，但**其他项目存在同名同类型文档**，上传即命中该文档。
- 本次为 100% 复现（1/1）。

## 处置

- 已保留页面截图：`docs/test-reports/evidence/20261202-upload-hr-prd-hijack.png`。
- 为避免污染后续正式统计，测试库将从生产快照**重新创建**；后续上传使用重命名副本（内容不变），并单独复现该缺陷。
