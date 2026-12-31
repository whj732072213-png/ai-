// 在真实的特殊字符路径中各扫描一次正常组件和一个故意损坏的组件，不能跳过检查。
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { copyFileSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import test from "node:test";

for (const [name, broken] of [
  ["check-event-bindings.mjs", '<template><button @click="save">保存</button></template>\n<script setup>function save(row) {}</script>'],
  ["check-template-leaks.mjs", '<template>\n<section> class="漏出的属性"></section>\n</template>'],
]) {
  test(name + " 在带中文、空格及特殊字符的项目目录中定位组件", (t) => {
    const root = mkdtempSync(join(tmpdir(), "测试 交付 #100% "));
    t.after(() => rmSync(root, { recursive:true, force:true }));
    mkdirSync(join(root, "scripts"));
    mkdirSync(join(root, "src"));
    const path = join(root, "scripts", name);
    copyFileSync(new URL(name, import.meta.url), path);
    const run = () => spawnSync(process.execPath, [path], { encoding:"utf8", cwd:root });
    const component = join(root, "src", "演练.vue");
    writeFileSync(component, "<template><button>保存</button></template>");
    const good = run();
    assert.equal(good.status, 0, good.stderr);
    writeFileSync(component, broken);
    const bad = run();
    assert.equal(bad.status, 1);
    assert.match(bad.stderr, /演练\.vue/);
  });
}
