import { getAiConfig } from "@/api/ai";

export function localDocument(kind?:string) {
  return !!kind && ["text","markdown","doc","docx","pdf"].includes(kind);
}

// 仅读本机配置状态，不测试连接或代用户切换模型。
export async function analysisConfigured():Promise<boolean|null> {
  try {
    const setting=await getAiConfig({silent:true,timeout:4500});
    const ready=setting.analysis_configured ?? setting.has_key;
    return typeof ready==="boolean" ? ready : null;
  } catch { return null; }
}
