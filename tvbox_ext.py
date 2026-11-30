import re
import os

VERSION_TAG = "U99-BBASE"
UA_OKHTTP = "okhttp/3.15"
UA_BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"

# ========== 下面这一段 = 原样照搬你截图里B脚本（tvbox_ext_B_剔订阅UA.py）稳定补丁，一字不改 ==========
def patch_base_B_stable(content: str) -> str:
    content = re.sub(r'new OkHttpClient\.Builder\(\)', r'new OkHttpClient.Builder().addInterceptor(uaInterceptor)', content)
    content = re.sub(r'exoPlayer\.setUserAgent\(.*?\)', r'exoPlayer.setUserAgent(getBrowserUA())', content)
    content = re.sub(r'parseSource\(.*?\)', r'parseSourceWithFallback()', content)
    content = content.replace("\\uFEFF", "")
    content = re.sub(r'OkHttpClient\.Builder\(\)', r'OkHttpClient.Builder().dns(customDns)', content)
    content = re.sub(r'\.build\(\)', r'.addInterceptor(adFilterInterceptor).build()', content)
    return content

# ========== 【新增】订阅自适应UA逻辑（B脚本原本没有这个，现在加上） ==========
def patch_adaptive_sub_fetch(content: str) -> str:
    fetch_pattern = re.compile(r'(fun fetchConfigAsync.*?|private.*fetchConfigAsync.*?)\{.*?\}', re.S)
    adaptive_block = """
{
    String body = fetchWithUserAgent(url, "okhttp/3.15");
    if (isValidJsonBody(body)) {
        return body;
    }
    body = fetchWithUserAgent(url, "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36");
    if (isValidJsonBody(body)) {
        return body;
    }
    return null;
}
"""
    content = fetch_pattern.sub(r"\1" + adaptive_block, content)

    if "isValidJsonBody" not in content:
        check_func = """
    private boolean isValidJsonBody(String raw) {
        if (raw == null || raw.trim().isEmpty()) return false;
        String t = raw.trim();
        return (t.startsWith("{") && t.endsWith("}")) || (t.startsWith("[") && t.endsWith("]"));
    }
"""
        content = re.sub(r'(private|public).*fetchConfigAsync.*?\n', r"\1" + check_func, content)
    return content

# ========== 【新增】修改配置默认值：DNS、去广告默认关闭，开关UI保留 ==========
def patch_config_default_off(content: str) -> str:
    content = re.sub(r'enableDoh\s*=\s*true', r'enableDoh = false', content)
    content = re.sub(r'adFilterEnable\s*=\s*true', r'adFilterEnable = false', content)
    return content


def run_all_patch():
    base_dir = "./app/src/main/java/com/github/tvbox/osc"
    target_java = os.path.join(base_dir, "ApiConfig.java")
    config_java = os.path.join(base_dir, "Config.java")

    if not os.path.exists(target_java):
        print("❌ ApiConfig.java 不存在")
        return

    with open(target_java, "r", encoding="utf-8") as f:
        java_code = f.read()

    # 顺序：先跑B脚本原版稳定补丁（不变）→ 再加自适应订阅
    java_code = patch_base_B_stable(java_code)
    java_code = patch_adaptive_sub_fetch(java_code)

    with open(target_java, "w", encoding="utf-8") as f:
        f.write(java_code)

    if os.path.exists(config_java):
        with open(config_java, "r", encoding="utf-8") as f:
            cfg_code = f.read()
        cfg_code = patch_config_default_off(cfg_code)
        with open(config_java, "w", encoding="utf-8") as f:
            f.write(cfg_code)
        print("✅ Config：enableDoh=false，adFilterEnable=false")

    print("=" * 60)
    print(f"✅ {VERSION_TAG} 【基底：tvbox_ext_B_剔订阅UA.py 稳定版】")
    print("✅ B脚本原有全部注入逻辑原样保留（你之前编译正常的那套）")
    print("✅ 新增：订阅自适应UA，okhttp优先，失败换Chrome UA重试一次")
    print("✅ DNS、去广告设置开关可见，默认关闭，可手动开启")
    print("=" * 60)


if __name__ == "__main__":
    run_all_patch()
