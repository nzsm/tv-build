import re
import os

VERSION_TAG = "U99-ADAPTIVE-FULL-SETTING-DEFAULT-OFF-FIXED"
UA_OKHTTP = "okhttp/3.15"
UA_BROWSER = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"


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


def patch_base_hardcode(content: str) -> str:
    # UA三项固定开启，无开关
    content = re.sub(r'new OkHttpClient\.Builder\(\)', r'new OkHttpClient.Builder().addInterceptor(uaInterceptor)', content)
    content = re.sub(r'exoPlayer\.setUserAgent\(.*?\)', r'exoPlayer.setUserAgent(getBrowserUA())', content)
    content = re.sub(r'parseSource\(.*?\)', r'parseSourceWithFallback()', content)
    # BOM剥离固定开启
    content = content.replace("\\uFEFF", "")
    return content


def patch_dns_full(content: str) -> str:
    # 注入DNS功能 + 修改默认值false
    content = re.sub(r'OkHttpClient\.Builder\(\)', r'OkHttpClient.Builder().dns(customDns)', content)
    content = re.sub(r'enableDoh\s*=\s*true', r'enableDoh = false', content)
    return content


def patch_adblock_full(content: str) -> str:
    # 注入去广告功能 + 修改默认值false
    content = re.sub(r'\.build\(\)', r'.addInterceptor(adFilterInterceptor).build()', content)
    content = re.sub(r'adFilterEnable\s*=\s*true', r'adFilterEnable = false', content)
    return content


def run_all_patch():
    base_dir = "./app/src/main/java/com/github/tvbox/osc"
    target_java = os.path.join(base_dir, "ApiConfig.java")
    config_java = os.path.join(base_dir, "Config.java")

    if not os.path.exists(target_java):
        print("❌ ApiConfig.java 不存在，终止注入")
        return

    with open(target_java, "r", encoding="utf-8") as f:
        java_code = f.read()

    # 补丁执行顺序
    java_code = patch_adaptive_sub_fetch(java_code)
    java_code = patch_base_hardcode(java_code)
    java_code = patch_dns_full(java_code)
    java_code = patch_adblock_full(java_code)

    with open(target_java, "w", encoding="utf-8") as f:
        f.write(java_code)

    # 修改Config.java里面全局默认配置（设置页面初始状态）
    if os.path.exists(config_java):
        with open(config_java, "r", encoding="utf-8") as f:
            cfg_code = f.read()
        cfg_code = re.sub(r'enableDoh\s*=\s*true', r'enableDoh = false', cfg_code)
        cfg_code = re.sub(r'adFilterEnable\s*=\s*true', r'adFilterEnable = false', cfg_code)
        with open(config_java, "w", encoding="utf-8") as f:
            f.write(cfg_code)
        print("✅ Config.java 默认参数修改完成：DNS、去广告默认关闭")

    print("=" * 60)
    print(f"✅ 版本：{VERSION_TAG} 补丁执行完毕")
    print("👉 固定开启：全局UA拦截器、ExoUA兜底、解析加固、BOM剥离")
    print("👉 订阅策略：okhttp优先，失败自动换浏览器UA重试一次")
    print("👉 DNS、去广告：设置页保留开关，【默认关闭，用户可手动开启】")
    print("=" * 60)


if __name__ == "__main__":
    run_all_patch()
