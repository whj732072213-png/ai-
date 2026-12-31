<template>
  <!-- 纵向步骤卡片：默认态显示编号/操作摘要/配置状态，点击展开详细配置 -->
  <div
    class="step-card"
    :class="{ expanded: expanded, incomplete: !complete, dragging: isDragging }"
    :draggable="draggable"
    @dragstart="onDragStart"
    @dragover.prevent="onDragOver"
    @drop.prevent="onDrop"
    @dragend="onDragEnd"
  >
    <div class="step-head" @click="emit('toggle')">
      <span class="drag-handle" title="拖拽排序">⠿</span>
      <span class="step-no">{{ index + 1 }}</span>
      <span class="step-action" :class="{ assert: step.action.startsWith('assert_') }">{{ actionLabel(step.action) }}</span>
      <span class="step-summary">{{ summary }}</span>
      <el-tag v-if="!complete" size="small" type="danger" effect="light" class="status-tag">待完善</el-tag>
      <el-tag v-else size="small" type="success" effect="light" class="status-tag">已配置</el-tag>
      <span class="spacer" />
      <el-dropdown trigger="click" @command="onCommand" @click.stop>
        <el-button link class="more-btn" title="更多操作">⋯</el-button>
        <template #dropdown>
          <el-dropdown-menu>
            <el-dropdown-item :command="'move:-1'" :disabled="index === 0">上移</el-dropdown-item>
            <el-dropdown-item :command="'move:1'" :disabled="index >= total - 1">下移</el-dropdown-item>
            <el-dropdown-item command="copy">复制此步</el-dropdown-item>
            <el-dropdown-item command="delete" divided>删除此步</el-dropdown-item>
          </el-dropdown-menu>
        </template>
      </el-dropdown>
      <el-icon class="chevron" :class="{ rotated: expanded }"><ArrowDown /></el-icon>
    </div>

    <div v-if="expanded" class="step-body" @click.stop>
      <div v-if="issues.length" class="issues">
        <el-icon><WarningFilled /></el-icon>
        <span v-for="issue in issues" :key="issue" class="issue">{{ issue }}</span>
      </div>

      <!-- 动态配置表单：仅展示当前操作所需字段（与后端模型字段一一对应） -->
      <div class="field-grid">
        <label class="field field-full">
          <span class="field-label">操作类型</span>
          <el-select v-model="step.action" aria-label="操作类型" @change="onActionChange" style="width: 100%" placeholder="选择这一步做什么">
            <el-option v-for="action in ACTIONS" :key="action" :label="actionLabel(action)" :value="action"
              :disabled="action === 'repeat' && group !== 'steps'" />
          </el-select>
        </label>

        <template v-if="step.action === 'navigate'">
          <label class="field">
            <span class="field-label">页面路径</span>
            <el-input v-model="step.url" placeholder="如 /login 或 /requirements" />
          </label>
          <p class="field-hint">打开被测网站的指定页面（相对测试环境地址）。</p>
        </template>

        <template v-else-if="step.action === 'reload'">
          <p class="field-hint">重新加载当前页面（常用于验证「刷新后数据仍在」）。</p>
        </template>

        <template v-else-if="step.action === 'assert_url'">
          <label class="field">
            <span class="field-label">预期网址</span>
            <el-input v-model="step.expected" placeholder="如 /requirements" />
          </label>
          <label class="field">
            <span class="field-label">提取网址到变量（可选）</span>
            <el-input v-model="step.extractAs" aria-label="提取网址到变量" placeholder="如 page_url" />
          </label>
          <p class="field-hint">验证网址后，可把本次网址保存到变量供后续步骤使用。</p>
        </template>

        <!-- T2.2：固定次数循环（子步骤递归编辑，禁止嵌套循环） -->
        <template v-else-if="step.action === 'repeat'">
          <label class="field">
            <span class="field-label">循环次数（1–20）</span>
            <el-input-number v-model="step.times" aria-label="循环次数" :min="1" :max="20" style="width: 100%" />
          </label>
          <div class="field field-full">
            <span class="field-label">循环体（子步骤，从上到下执行）</span>
            <div class="sub-steps">
              <E2EStepCard
                v-for="(sub, subIndex) in step.steps"
                :key="subIndex"
                :data-substep="subIndex"
                :step="sub"
                :index="subIndex"
                :total="step.steps!.length"
                :expanded="!!sub._expanded"
                group="repeat-sub"
                :available-vars="availableVars"
                :draggable="false"
                @toggle="sub._expanded = !sub._expanded"
                @copy="onSubCopy"
                @remove="onSubRemove"
                @move="onSubMove"
                @drag="noop"
              />
              <el-button size="small" plain @click="onSubAdd">＋ 添加子步骤</el-button>
            </div>
          </div>
          <p class="field-hint">
            循环体按顺序执行 N 次，每轮独立记录结果（执行记录里带「第 N 轮」）；子步骤失败会中断循环并标记失败；子步骤不允许再嵌套循环。
          </p>
        </template>

        <!-- T1.3：表格/弹窗专用动作（字段语义与常规动作不同） -->
        <template v-else-if="step.action === 'check_table_row' || step.action === 'click_table_row'">
          <label class="field">
            <span class="field-label">行怎么找到（行标志）</span>
            <el-select v-model="step.row!.type">
              <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
            </el-select>
          </label>
          <label v-if="step.row!.type === 'role'" class="field">
            <span class="field-label">行标志元素角色</span>
            <el-input v-model="step.row!.role" placeholder="如 cell（单元格）" />
          </label>
          <label v-if="step.row!.type === 'role'" class="field">
            <span class="field-label">行标志文字</span>
            <el-input v-model="step.row!.name" placeholder="如 张三" />
          </label>
          <label v-else-if="step.row!.type === 'test_id'" class="field">
            <span class="field-label">行标志 test-id 值</span>
            <el-input v-model="step.row!.value" placeholder="如 row-001" />
          </label>
          <label v-else class="field">
            <span class="field-label">{{ step.row!.type === "css" ? "行 CSS 选择器" : step.row!.type === "xpath" ? "行 XPath 表达式" : "行标志名称/文案" }}</span>
            <el-input v-model="step.row!.name" placeholder="行内标志文本（如 张三）" />
          </label>
          <label class="field">
            <span class="field-label">{{ step.action === "click_table_row" ? "行内按钮（必填）" : "行内勾选框（可选）" }}</span>
            <el-select
              :model-value="step.target?.type ?? ''"
              clearable
              :placeholder="step.action === 'click_table_row' ? '如 按钮·删除' : '默认：行内 checkbox'"
              @update:model-value="onInnerTargetType"
            >
              <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
            </el-select>
          </label>
          <template v-if="step.target">
            <label v-if="step.target.type === 'role'" class="field">
              <span class="field-label">行内元素角色</span>
              <el-input v-model="step.target.role" placeholder="如 button / checkbox" />
            </label>
            <label v-if="step.target.type === 'role'" class="field">
              <span class="field-label">行内元素文字</span>
              <el-input v-model="step.target.name" placeholder="如 删除" />
            </label>
            <label v-else-if="step.target.type === 'test_id'" class="field">
              <span class="field-label">行内 test-id 值</span>
              <el-input v-model="step.target.value" placeholder="如 row-del-1" />
            </label>
            <label v-else class="field">
              <span class="field-label">{{ step.target.type === "css" ? "行内 CSS 选择器" : step.target.type === "xpath" ? "行内 XPath 表达式" : "行内名称/文案" }}</span>
              <el-input v-model="step.target.name" placeholder="行内目标（如 删除 / .row-check）" />
            </label>
          </template>
          <p class="field-hint">
            {{ step.action === "check_table_row" ? "勾选「行标志所在行」内的勾选框" : "点击「行标志所在行」内的按钮" }}；
            页面固定列双渲染造成的重复元素由执行引擎自动容错。
          </p>
        </template>

        <template v-else-if="step.action === 'select_modal_row'">
          <label class="field">
            <span class="field-label">弹窗行怎么找到（行标志）</span>
            <el-select v-model="step.target!.type">
              <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
            </el-select>
          </label>
          <label v-if="step.target!.type === 'role'" class="field">
            <span class="field-label">行标志元素角色</span>
            <el-input v-model="step.target!.role" placeholder="如 cell" />
          </label>
          <label v-if="step.target!.type === 'role'" class="field">
            <span class="field-label">行标志文字</span>
            <el-input v-model="step.target!.name" placeholder="如 政策包 B" />
          </label>
          <label v-else-if="step.target!.type === 'test_id'" class="field">
            <span class="field-label">行标志 test-id 值</span>
            <el-input v-model="step.target!.value" placeholder="如 policy-b" />
          </label>
          <label v-else class="field">
            <span class="field-label">{{ step.target!.type === "css" ? "行 CSS 选择器" : step.target!.type === "xpath" ? "行 XPath 表达式" : "行标志名称/文案" }}</span>
            <el-input v-model="step.target!.name" placeholder="弹窗内行标志文本（如 政策包 B）" />
          </label>
          <label class="field">
            <span class="field-label">弹窗标志（可选）</span>
            <el-select :model-value="step.modal?.type ?? ''" clearable placeholder="默认：当前唯一打开的弹窗" @update:model-value="onModalType">
              <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
            </el-select>
          </label>
          <template v-if="step.modal">
            <label v-if="step.modal.type === 'role'" class="field">
              <span class="field-label">弹窗标志角色</span>
              <el-input v-model="step.modal.role" placeholder="如 dialog" />
            </label>
            <label v-if="step.modal.type === 'role'" class="field">
              <span class="field-label">弹窗标志文字</span>
              <el-input v-model="step.modal.name" placeholder="如 选择政策包" />
            </label>
            <label v-else-if="step.modal.type === 'test_id'" class="field">
              <span class="field-label">弹窗标志 test-id 值</span>
              <el-input v-model="step.modal.value" placeholder="如 pick-dialog" />
            </label>
            <label v-else class="field">
              <span class="field-label">{{ step.modal.type === "css" ? "弹窗 CSS 选择器" : step.modal.type === "xpath" ? "弹窗 XPath 表达式" : "弹窗标志名称/文案" }}</span>
              <el-input v-model="step.modal.name" placeholder="弹窗内标志文本（如 选择政策包）" />
            </label>
          </template>
          <p class="field-hint">点击指定弹窗中的行（如搜索弹窗里选一条结果）；多个弹窗同时打开时用「弹窗标志」区分。</p>
        </template>

        <template v-else-if="step.action === 'check_all_visible'">
          <label class="field">
            <span class="field-label">勾选项定位（可选）</span>
            <el-select :model-value="step.target?.type ?? ''" clearable placeholder="默认：页面内全部 checkbox" @update:model-value="onInnerTargetType">
              <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
            </el-select>
          </label>
          <template v-if="step.target">
            <label v-if="step.target.type === 'role'" class="field">
              <span class="field-label">勾选项角色</span>
              <el-input v-model="step.target.role" placeholder="如 checkbox" />
            </label>
            <label v-if="step.target.type === 'role'" class="field">
              <span class="field-label">勾选项文字</span>
              <el-input v-model="step.target.name" placeholder="留空匹配任意 checkbox" />
            </label>
            <label v-else-if="step.target.type === 'test_id'" class="field">
              <span class="field-label">勾选项 test-id 值</span>
              <el-input v-model="step.target.value" placeholder="如 row-check" />
            </label>
            <label v-else class="field">
              <span class="field-label">{{ step.target.type === "css" ? "勾选项 CSS 选择器" : step.target.type === "xpath" ? "勾选项 XPath 表达式" : "勾选项名称/文案" }}</span>
              <el-input v-model="step.target.name" placeholder="如 .row-check" />
            </label>
          </template>
          <label class="field">
            <span class="field-label">限定作用域（可选）</span>
            <el-select v-model="scopeType" clearable placeholder="整页范围内勾选">
              <el-option v-for="type in SCOPE_TYPES" :key="type" :label="scopeLabel(type)" :value="type" />
            </el-select>
          </label>
          <template v-if="step.scope?.type">
            <label class="field">
              <span class="field-label">作用域怎么找到</span>
              <el-select v-model="step.scope.locator.type">
                <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
              </el-select>
            </label>
            <label v-if="step.scope.locator.type === 'role'" class="field">
              <span class="field-label">作用域元素角色</span>
              <el-input v-model="step.scope.locator.role" placeholder="如 table" />
            </label>
            <label v-if="step.scope.locator.type === 'role'" class="field">
              <span class="field-label">作用域文字/标志</span>
              <el-input v-model="step.scope.locator.name" placeholder="容器标志文本" />
            </label>
            <label v-else-if="step.scope.locator.type === 'test_id'" class="field">
              <span class="field-label">作用域 test-id 值</span>
              <el-input v-model="step.scope.locator.value" placeholder="如 emp-table" />
            </label>
            <label v-else class="field">
              <span class="field-label">{{ step.scope.locator.type === "css" ? "作用域 CSS 选择器" : step.scope.locator.type === "xpath" ? "作用域 XPath 表达式" : "作用域名称/文案" }}</span>
              <el-input v-model="step.scope.locator.name" placeholder="直接指向容器元素（如 table）" />
            </label>
          </template>
          <p class="field-hint">把可见的勾选项全部勾上（已勾选的跳过）；建议用 CSS 指定行勾选框，并用作用域限定范围。</p>
        </template>

        <template v-else>
          <label class="field">
            <span class="field-label">怎么找到元素</span>
            <el-select v-model="step.target!.type">
              <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
            </el-select>
          </label>
          <label v-if="step.target!.type === 'role'" class="field">
            <span class="field-label">元素角色</span>
            <el-input v-model="step.target!.role" placeholder="如 button（按钮）/ link（链接）/ dialog（弹窗）" />
          </label>
          <label v-if="step.target!.type === 'role'" class="field">
            <span class="field-label">按钮/元素文字</span>
            <el-input v-model="step.target!.name" placeholder="如「保存」，留空则匹配任意文字" />
          </label>
          <label v-else-if="step.target!.type === 'test_id'" class="field">
            <span class="field-label">test-id 值</span>
            <el-input v-model="step.target!.value" placeholder="如 submit-btn" />
          </label>
          <label v-else class="field">
            <span class="field-label">{{ step.target!.type === "css" ? "CSS 选择器" : step.target!.type === "xpath" ? "XPath 表达式" : "名称/文案" }}</span>
            <el-input
              v-model="step.target!.name"
              :placeholder="step.target!.type === 'placeholder' ? '输入框的提示文字' : step.target!.type === 'label' ? '表单标签文字' : step.target!.type === 'text' ? '页面上的文本' : step.target!.type === 'xpath' ? '如 //button[@id=\'save\']' : '如 .btn-submit'"
            />
          </label>
          <label v-if="['role', 'label', 'text'].includes(step.target!.type)" class="field field-inline">
            <span class="field-label">精确匹配</span>
            <el-switch v-model="step.target!.exact" />
            <span class="field-hint-inline">开启后要求文字完全一致</span>
          </label>

          <!-- T1.2：作用域与匹配策略（仅操作类动作，可选） -->
          <template v-if="['click', 'fill', 'select_option', 'check', 'uncheck', 'hover'].includes(step.action)">
            <label class="field">
              <span class="field-label">作用域（可选）</span>
              <el-select v-model="scopeType" clearable placeholder="整页查找（不限定作用域）">
                <el-option v-for="type in SCOPE_TYPES" :key="type" :label="scopeLabel(type)" :value="type" />
              </el-select>
              <span class="field-hint-inline">页面有多个相同元素时先圈定范围：如两个「新增」按钮、弹窗内外同名「确认」、多行表格里的行内按钮</span>
            </label>
            <template v-if="step.scope?.type">
              <label class="field">
                <span class="field-label">作用域怎么找到</span>
                <el-select v-model="step.scope.locator.type">
                  <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
                </el-select>
              </label>
              <label v-if="step.scope.locator.type === 'role'" class="field">
                <span class="field-label">作用域元素角色</span>
                <el-input v-model="step.scope.locator.role" placeholder="如 dialog" />
              </label>
              <label v-if="step.scope.locator.type === 'role'" class="field">
                <span class="field-label">作用域文字/标志</span>
                <el-input v-model="step.scope.locator.name" :placeholder="scopeNamePlaceholder" />
              </label>
              <label v-else-if="step.scope.locator.type === 'test_id'" class="field">
                <span class="field-label">作用域 test-id 值</span>
                <el-input v-model="step.scope.locator.value" placeholder="如 pick-dialog" />
              </label>
              <label v-else class="field">
                <span class="field-label">{{ step.scope.locator.type === "css" ? "作用域 CSS 选择器" : step.scope.locator.type === "xpath" ? "作用域 XPath 表达式" : "作用域名称/文案" }}</span>
                <el-input v-model="step.scope.locator.name" :placeholder="scopeNamePlaceholder" />
              </label>
            </template>
            <label class="field">
              <span class="field-label">匹配策略</span>
              <el-select v-model="step.match" clearable @change="onMatchChange" placeholder="唯一匹配（默认）">
                <el-option v-for="match in MATCH_VALUES" :key="match" :label="matchLabel(match)" :value="match" />
              </el-select>
            </label>
            <label v-if="step.match === 'nth'" class="field">
              <span class="field-label">第 N 个（从 0 开始）</span>
              <el-input-number v-model="step.index" aria-label="匹配序号" :min="0" style="width: 100%" />
            </label>

            <!-- T2.1：条件执行（可选） -->
            <label class="field field-inline">
              <span class="field-label">条件执行</span>
              <el-switch :model-value="!!step.when" @update:model-value="onWhenToggle" />
              <span class="field-hint-inline">条件不成立时此步跳过（skipped），不视为失败——用于「不一定出现的弹窗/提示」</span>
            </label>
            <template v-if="step.when">
              <label class="field">
                <span class="field-label">条件类型</span>
                <el-select v-model="step.when.condition">
                  <el-option v-for="condition in WHEN_CONDITIONS" :key="condition" :label="whenLabel(condition)" :value="condition" />
                </el-select>
              </label>
              <label v-if="['count_gt', 'count_eq'].includes(step.when.condition)" class="field">
                <span class="field-label">数量 N</span>
                <el-input-number v-model="step.when.count" aria-label="条件数量" :min="0" style="width: 100%" />
              </label>
              <label class="field">
                <span class="field-label">条件目标（可选）</span>
                <el-select :model-value="step.when.target?.type ?? ''" clearable placeholder="默认：检查本步骤的元素" @update:model-value="onWhenTargetType">
                  <el-option v-for="type in LOCATOR_TYPES" :key="type" :label="locatorLabel(type)" :value="type" />
                </el-select>
              </label>
              <template v-if="step.when.target">
                <label v-if="step.when.target.type === 'role'" class="field">
                  <span class="field-label">条件目标角色</span>
                  <el-input v-model="step.when.target.role" placeholder="如 dialog" />
                </label>
                <label v-if="step.when.target.type === 'role'" class="field">
                  <span class="field-label">条件目标文字</span>
                  <el-input v-model="step.when.target.name" placeholder="如 可选确认" />
                </label>
                <label v-else-if="step.when.target.type === 'test_id'" class="field">
                  <span class="field-label">条件目标 test-id 值</span>
                  <el-input v-model="step.when.target.value" placeholder="如 optional-dialog" />
                </label>
                <label v-else class="field">
                  <span class="field-label">{{ step.when.target.type === "css" ? "条件目标 CSS 选择器" : step.when.target.type === "xpath" ? "条件目标 XPath 表达式" : "条件目标名称/文案" }}</span>
                  <el-input v-model="step.when.target.name" placeholder="如 可选确认" />
                </label>
              </template>
            </template>
          </template>

          <label v-if="step.action === 'fill' || step.action === 'select_option'" class="field">
            <span class="field-label">
              {{ step.action === "fill" ? "输入内容" : "选择的值" }}
              <el-popover placement="bottom-start" :width="380" trigger="click">
                <template #reference>
                  <el-button size="small" link type="primary">＋插入变量</el-button>
                </template>
                <div class="var-pop">
                  <div v-for="group in VARIABLE_GROUPS" :key="group.key" class="var-group">
                    <div class="var-group-title">{{ group.label }}</div>
                    <div class="var-group-desc">{{ group.description }}</div>
                    <div class="var-items">
                      <el-tag
                        v-for="item in group.items"
                        :key="item.syntax"
                        size="small"
                        class="var-item"
                        @click="insertVar('value', item.syntax)"
                      >
                        {{ item.label }}
                        <code>{{ item.syntax }}</code>
                      </el-tag>
                    </div>
                  </div>
                </div>
              </el-popover>
            </span>
            <el-input v-model="step.value" :placeholder="step.action === 'fill' ? '直接写要输入的文字；也可用 ${auth_username} 等变量' : '下拉项的值'" />
            <div v-if="usesAuthCredential" class="field-hint-inline credential-hint">
              <strong>这个值是环境凭证变量，不需要你填写明文：</strong>
              <span>执行时从「测试环境」里配置的表单登录账号/密码自动注入（加密保存，场景里不出现密码）。</span>
              <a href="/e2e/environments" target="_blank" rel="noopener">去测试环境页查看/修改凭证</a>
            </div>
            <div v-if="step.action === 'fill'" class="field-hint-inline var-guide">
              可用变量：<br />
              <strong>环境凭证</strong>：${auth_username}（登录账号）、${auth_password}（登录密码）——取自测试环境的表单登录配置，执行时注入；<br />
              <strong>动态函数</strong>：${uuid} ${date:today} ${date:+1M} ${rand:6} ${seq} ${pad:x,3,0} ${upper:x} ${lower:x}——同一场景内同表达式取同值（创建/删除同值），${seq} 每次出现自增；<br />
              <strong>业务链变量</strong>：${timestamp}（本次执行时间戳）、${chain_timestamp}（同一业务链内共享）、${created_name} 等（前序步骤「提取为变量」的产出）。
            </div>
          </label>
          <label v-if="step.action === 'wait_for'" class="field">
            <span class="field-label">等待条件</span>
            <el-select :model-value="step.state ?? 'visible'" @update:model-value="step.state = $event">
              <el-option v-for="(label, value) in WAIT_STATE_MAP" :key="value" :label="label" :value="value" />
            </el-select>
          </label>
          <label v-if="step.action === 'assert_text'" class="field">
            <span class="field-label">
              预期文本
              <el-popover placement="bottom-start" :width="380" trigger="click">
                <template #reference>
                  <el-button size="small" link type="primary">＋插入变量</el-button>
                </template>
                <div class="var-pop">
                  <div v-for="group in VARIABLE_GROUPS" :key="group.key" class="var-group">
                    <div class="var-group-title">{{ group.label }}</div>
                    <div class="var-group-desc">{{ group.description }}</div>
                    <div class="var-items">
                      <el-tag
                        v-for="item in group.items"
                        :key="item.syntax"
                        size="small"
                        class="var-item"
                        @click="insertVar('expected', item.syntax)"
                      >
                        {{ item.label }}
                        <code>{{ item.syntax }}</code>
                      </el-tag>
                    </div>
                  </div>
                </div>
              </el-popover>
            </span>
            <el-input v-model="step.expected" placeholder="页面应包含的文字" />
          </label>
          <label v-if="step.action === 'assert_value'" class="field">
            <span class="field-label">
              预期输入值
              <el-popover placement="bottom-start" :width="380" trigger="click">
                <template #reference>
                  <el-button size="small" link type="primary">＋插入变量</el-button>
                </template>
                <div class="var-pop">
                  <div v-for="group in VARIABLE_GROUPS" :key="group.key" class="var-group">
                    <div class="var-group-title">{{ group.label }}</div>
                    <div class="var-group-desc">{{ group.description }}</div>
                    <div class="var-items">
                      <el-tag
                        v-for="item in group.items"
                        :key="item.syntax"
                        size="small"
                        class="var-item"
                        @click="insertVar('expected', item.syntax)"
                      >
                        {{ item.label }}
                        <code>{{ item.syntax }}</code>
                      </el-tag>
                    </div>
                  </div>
                </div>
              </el-popover>
            </span>
            <el-input v-model="step.expected" placeholder="输入框/下拉当前应显示的值，如 已生效 / C-20261210" />
            <div class="field-hint-inline" v-if="step.action === 'assert_value'">
              读取目标输入框或下拉的当前值做断言（不依赖页面文本）；下拉组件（如 Directus v-select）也能读。关闭「精确匹配」时按包含判断。
            </div>
          </label>
          <label v-if="step.action === 'assert_value'" class="field field-inline">
            <span class="field-label">精确匹配</span>
            <el-switch :model-value="step.exact !== false" @update:model-value="(value) => (step.exact = value)" />
            <span class="field-hint-inline">开启=值必须完全一致；关闭=包含即可</span>
          </label>
          <label v-if="step.action === 'assert_count'" class="field">
            <span class="field-label">预期数量</span>
            <el-input-number v-model="step.expectedCount" aria-label="预期数量" :min="0" style="width: 100%" />
          </label>
          <label v-if="['assert_text', 'assert_count', 'assert_value'].includes(step.action)" class="field">
            <span class="field-label">提取为变量（可选）</span>
            <el-input v-model="step.extractAs" aria-label="提取为变量" placeholder="如 created_name，后续步骤可用 ${created_name}" />
            <span class="field-hint-inline">断言通过后把实际内容/网址/数量存进变量，供链内后续步骤引用（如清理时删除刚创建的数据）</span>
          </label>
          <p v-if="step.action === 'click'" class="field-hint">点击该元素（元素不存在或匹配多个会明确报错）。</p>
          <p v-if="step.action === 'assert_visible'" class="field-hint">验证该元素可见（页面弹窗/列表刷新后的状态确认）。</p>
          <p v-if="step.action === 'assert_hidden'" class="field-hint">反向断言：验证该元素不可见或不存在（元素可见则失败）——用于「错误提示不应出现」「弹窗已关闭」。</p>
          <p v-if="step.action === 'hover'" class="field-hint">把鼠标悬停到该元素上（展开下拉菜单/浮层等，不点击）。</p>
        </template>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, ref } from "vue";
import { ArrowDown, WarningFilled } from "@element-plus/icons-vue";
import { e2eActionLabel, e2eLocatorLabel, e2eMatchLabel, e2eScopeLabel, e2eWhenLabel } from "@/utils/labels";
import { VARIABLE_GROUPS } from "@/utils/variables";
import {
  type E2EStepRow,
  E2E_ACTIONS,
  E2E_LOCATOR_TYPES,
  E2E_MATCH_VALUES,
  E2E_SCOPE_TYPES,
  E2E_WAIT_STATE_MAP,
  E2E_WHEN_CONDITIONS,
  e2eStepComplete,
  e2eStepIssues,
  e2eStepSummary,
  makeE2EStep,
} from "@/utils/e2eSteps";

const props = defineProps<{
  step: E2EStepRow;
  /** 场景内已提取的变量（断言步骤「提取为变量」的产物），用于未定义变量提示与插入器说明 */
  availableVars?: string[];
  index: number;
  total: number;
  expanded: boolean;
  group: "steps" | "cleanup" | "repeat-sub";
  draggable?: boolean;
}>();

const emit = defineEmits<{
  (e: "toggle"): void;
  (e: "copy", group: string, index: number): void;
  (e: "remove", group: string, index: number): void;
  (e: "move", group: string, index: number, delta: number): void;
  (e: "drag", group: string, from: number, to: number): void;
}>();

const LOCATOR_TYPES = E2E_LOCATOR_TYPES;
const WAIT_STATE_MAP = E2E_WAIT_STATE_MAP;
const ACTIONS = E2E_ACTIONS;
const SCOPE_TYPES = E2E_SCOPE_TYPES;
const MATCH_VALUES = E2E_MATCH_VALUES;
const WHEN_CONDITIONS = E2E_WHEN_CONDITIONS;
const isDragging = ref(false);

/** T1.2：作用域类型选择——未配置时清空整个 scope；配置时初始化 locator 结构 */
/** 输入值是否引用环境凭证变量（用于解释「值从哪来、不用自己填」） */
const usesAuthCredential = computed(() => /\$\{auth_(username|password)\}/.test(props.step.value || ""));

const scopeType = computed({
  get: () => props.step.scope?.type ?? "",
  set: (value: string) => {
    if (!value) {
      props.step.scope = undefined;
      return;
    }
    props.step.scope = { type: value, locator: { type: "text", role: "", name: "", value: "" } };
  },
});

/** 只在用户新选第 N 项时给起始值，历史异常序号仍需明确填写。 */
function onMatchChange(value: string) {
  if (value === "nth" && props.step.index === undefined) props.step.index = 0;
}

/** T1.3：行内目标/勾选项定位方式（clearable）——选择时初始化结构，清空时移除 */
function onInnerTargetType(value: string | undefined) {
  if (!value) {
    props.step.target = undefined;
    return;
  }
  props.step.target = { type: value, role: "", name: "", value: "" };
}

/** T1.3：弹窗标志定位方式（clearable） */
function onModalType(value: string | undefined) {
  if (!value) {
    props.step.modal = undefined;
    return;
  }
  props.step.modal = { type: value, role: "", name: "", value: "" };
}

/** T2.1：条件执行开关——开启时初始化条件结构，关闭时清空 */
function onWhenToggle(enabled: boolean | string | number) {
  if (!enabled) {
    props.step.when = undefined;
    return;
  }
  props.step.when = { condition: "visible", count: 0 };
}

/** T2.1：条件目标定位方式（clearable） */
function onWhenTargetType(value: string | undefined) {
  if (!props.step.when) return;
  if (!value) {
    props.step.when.target = undefined;
    return;
  }
  props.step.when.target = { type: value, role: "", name: "", value: "" };
}

/** T2.2：循环体子步骤操作（递归卡片的事件在本地消化，不上抛到根列表） */
function onSubAdd() {
  if (!props.step.steps) props.step.steps = [];
  props.step.steps.push(makeE2EStep("click"));
}

function onSubRemove(_group: string, index: number) {
  props.step.steps?.splice(index, 1);
}

function onSubCopy(_group: string, index: number) {
  const source = props.step.steps![index];
  const clone = JSON.parse(JSON.stringify(source)) as E2EStepRow;
  clone._expanded = true;
  props.step.steps?.splice(index + 1, 0, clone);
}

function onSubMove(_group: string, index: number, delta: number) {
  const list = props.step.steps!;
  const target = index + delta;
  if (target < 0 || target >= list.length) return;
  const [item] = list.splice(index, 1);
  list.splice(target, 0, item);
}

// eslint-disable-next-line @typescript-eslint/no-empty-function
function noop() {}

const scopeNamePlaceholder = computed(() =>
  props.step.scope?.type === "card" || props.step.scope?.type === "container"
    ? '直接指向容器元素（如 [aria-label="卡片 1"]）'
    : props.step.scope?.type === "row"
      ? "行内标志文本（如 数据行 2）"
      : "弹窗内标志文本（如 选择政策包）",
);

/** 切换操作类型：重置为该类型的干净字段（清掉上一种类型遗留的值，保持与后端模型一一对应）。 */
function onActionChange() {
  const action = props.step.action;
  const base: Partial<E2EStepRow> = { action };
  if (action === "navigate") {
    base.url = "";
  } else if (action === "reload") {
    /* 无字段 */
  } else if (action === "assert_url") {
    base.expected = "";
  } else if (action === "check_table_row" || action === "click_table_row") {
    base.row = { type: "text", role: "", name: "", value: "" };
    if (action === "click_table_row") base.target = { type: "role", role: "button", name: "", value: "", exact: false };
  } else if (action === "select_modal_row") {
    base.target = { type: "text", role: "", name: "", value: "", exact: false };
  } else if (action === "check_all_visible") {
    /* 全部可选：不预置字段 */
  } else if (action === "repeat") {
    base.times = 1;
    base.steps = [makeE2EStep("click")];
  } else {
    base.target = { type: "role", role: "", name: "", value: "", exact: false };
    if (action === "fill" || action === "select_option") base.value = "";
    if (action === "wait_for") base.state = "visible";
    if (action === "assert_text") base.expected = "";
    if (action === "assert_value") { base.expected = ""; base.exact = true; }
    if (action === "assert_count") base.expectedCount = 0;
  }
  props.step.url = undefined;
  props.step.expected = undefined;
  props.step.value = undefined;
  props.step.state = undefined;
  props.step.expectedCount = undefined;
  props.step.extractAs = "";
  props.step.exact = undefined;
  props.step.target = undefined;
  props.step.scope = undefined; // T1.2：切换动作清空作用域/匹配配置
  props.step.match = undefined;
  props.step.index = undefined;
  props.step.row = undefined; // T1.3：切换动作清空行/弹窗标志
  props.step.modal = undefined;
  props.step.when = undefined; // T2.1：切换动作清空条件配置
  props.step.times = undefined; // T2.2：切换动作清空循环配置
  props.step.steps = undefined;
  Object.assign(props.step, base);
}

const actionLabel = (action: string) => e2eActionLabel(action);
const locatorLabel = (type: string) => e2eLocatorLabel(type);
const scopeLabel = (type: string) => e2eScopeLabel(type);
const matchLabel = (match: string) => e2eMatchLabel(match);
const whenLabel = (condition: string) => e2eWhenLabel(condition);

const cleanupLoop = computed(() => props.group === "cleanup" && props.step.action === "repeat");
const complete = computed(() => !cleanupLoop.value && e2eStepComplete(props.step));
const issues = computed(() => {
  const result = e2eStepIssues(props.step, props.availableVars ? new Set(props.availableVars) : undefined);
  if (cleanupLoop.value) result.unshift("清理不支持循环，请按原顺序重新核对清理动作后逐步配置。");
  return result;
});
const summary = computed(() => e2eStepSummary(props.step));

/** 变量插入器：把 ${...} 追加到指定字段末尾（输入内容 / 预期值） */
function insertVar(field: "value" | "expected", syntax: string) {
  if (field === "value") props.step.value = String(props.step.value ?? "") + syntax;
  else props.step.expected = String(props.step.expected ?? "") + syntax;
}

function onCommand(command: string | number | object) {
  const cmd = String(command);
  if (cmd === "copy") emit("copy", props.group, props.index);
  else if (cmd === "delete") emit("remove", props.group, props.index);
  else if (cmd.startsWith("move:")) emit("move", props.group, props.index, Number(cmd.slice(5)));
}

function onDragStart(event: DragEvent) {
  if (!props.draggable) return;
  isDragging.value = true;
  event.dataTransfer?.setData("text/plain", `${props.group}:${props.index}`);
  if (event.dataTransfer) event.dataTransfer.effectAllowed = "move";
}

function onDragOver(event: DragEvent) {
  if (!props.draggable || !event.dataTransfer) return;
  event.dataTransfer.dropEffect = "move";
}

function onDrop(event: DragEvent) {
  const raw = event.dataTransfer?.getData("text/plain") ?? "";
  const [fromGroup, fromIndexRaw] = raw.split(":");
  if (!raw || fromGroup !== props.group) return;
  emit("drag", props.group, Number(fromIndexRaw), props.index);
}

function onDragEnd() {
  isDragging.value = false;
}
</script>

<style scoped>
.step-card {
  background: var(--app-card-bg);
  border: 1px solid var(--app-border);
  border-radius: var(--radius-lg);
  margin-bottom: 10px;
  transition: border-color 0.15s;
}
.step-card:hover {
  border-color: var(--el-color-primary-light-5);
  box-shadow: var(--shadow-sm);
}
.step-card.expanded {
  border-color: var(--app-brand);
  box-shadow: var(--shadow-sm);
}
.step-card.incomplete {
  border-left: 3px solid var(--app-danger);
}
.step-card.expanded.incomplete {
  border-left-color: var(--app-danger);
}
.step-card.dragging {
  opacity: 0.5;
  border-style: dashed;
}
.step-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 12px 14px;
  cursor: pointer;
  user-select: none;
}
.drag-handle {
  cursor: grab;
  color: var(--app-text-hint); /* F2：可操作图标 ≥3:1（原 muted 2.56:1） */
  font-size: 14px;
}
.step-no {
  width: 22px;
  height: 22px;
  border-radius: var(--radius-sm);
  background: var(--el-color-primary-light-9);
  color: var(--el-color-primary-dark-2); /* F2：浅蓝底上 6.7:1（原 brand 仅 4.49:1） */
  font-size: 12px;
  font-weight: 600;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.step-action {
  font-size: 13px;
  font-weight: 600;
  color: var(--app-text-primary);
  white-space: nowrap;
}
.step-action.assert {
  color: var(--app-brand);
}
.step-summary {
  flex: 1;
  min-width: 0;
  color: var(--app-text-secondary);
  font-size: 13px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.status-tag {
  flex-shrink: 0;
}
.spacer {
  flex: 1;
  max-width: 8px;
}
.more-btn {
  padding: 2px 6px;
  font-size: 16px;
  color: var(--app-text-secondary);
}
.chevron {
  color: var(--app-text-hint);
  transition: transform 0.15s;
}
.chevron.rotated {
  transform: rotate(180deg);
}
.step-body {
  border-top: 1px solid var(--app-border-light);
  padding: 14px 16px 16px;
}
.issues {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  background: var(--el-color-danger-light-9);
  border: 1px solid var(--el-color-danger-light-7);
  border-radius: var(--radius-md);
  padding: 8px 12px;
  margin-bottom: 12px;
  color: var(--el-color-danger-dark-2); /* F2：浅红底上 5.89:1（原 app-danger 仅 4.13:1） */
  font-size: 12px;
}
.issue {
  color: var(--el-color-danger-dark-2);
}
.field-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(260px, 1fr));
  gap: 12px 16px;
}
.field-full {
  grid-column: 1 / -1;
}
.field {
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.field-inline {
  flex-direction: row;
  align-items: center;
  gap: 8px;
}
.field-label {
  font-size: 12px;
  color: var(--app-text-secondary);
}
.field-hint {
  grid-column: 1 / -1;
  margin: 0;
  font-size: 12px;
  color: var(--app-text-secondary);
  line-height: 1.6;
}
.field-hint-inline {
  font-size: 12px;
  color: var(--app-text-secondary);
}
.sub-steps {
  display: flex;
  flex-direction: column;
  gap: 8px;
  margin-top: 6px;
}

.var-pop { max-height: 320px; overflow: auto; }
.var-group { margin-bottom: 10px; }
.var-group-title { font-size: 12px; font-weight: 600; color: var(--app-text-primary); }
.var-group-desc { font-size: 12px; color: var(--app-text-secondary); margin: 2px 0 6px; }
.var-items { display: flex; flex-wrap: wrap; gap: 6px; }
.var-item { cursor: pointer; }
.var-item code { margin-left: 4px; font-size: 12px; color: var(--el-color-primary); }
@media (max-width: 800px) {
  .step-head, .field-inline, .issues { flex-wrap: wrap; }
  .step-head { padding: 10px; gap: 5px; }
  .step-body { padding: 12px; }
  .step-summary { flex: 1 0 100%; order: 1; white-space: normal; overflow-wrap: anywhere; }
  .step-action { white-space: normal; }
  .field-grid { grid-template-columns: minmax(0, 1fr); }
  .field { min-width: 0; overflow-wrap: anywhere; }
  .field :deep(.el-select), .field :deep(.el-input) { max-width: 100%; }
}
</style>
