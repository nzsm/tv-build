#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""TVBox 二次定制补丁脚本 —— 对上游客户端源码做锚点增量注入，不改上游构建流程

用法：python3 tvbox_ext.py <源码目录> <默认订阅地址> <APP名称>

设计原则
  · 只做字符串锚点替换，每处替换都断言命中次数；锚点漂移就 fail 中止，绝不静默跳过。
  · 全流程可重复执行：第二遍检测到标记就跳过，不会重复注入。
  · 每个功能一个 apply_xxx()，由 main() 里的 _step() 顺序挂载，开关在文件上部统一控制。

脚本做的事
  一 界面：底栏 20 键（takagen 图标 26dp、汉字 10dp 细体、间距 6dp、无底板、去掉横向滚动）
         顶部/底部半透明底板、设置页三列、片头片尾对齐、进度条、控制栏蒙版
  二 播放：比例修复（IJK 按 SAR 折算、Exo 回上游）、起播提速（IJK 探测 1s、Exo 水位 8s/20s、死线路 15s 换线）
         解析失败自动换解析器、Exo/IJK 空 UA 兜底
  三 订阅：连接失败重试、文本剥 BOM；拉订阅 okhttp 优先，失败换浏览器 UA 只重试一次（不循环）
  四 默认值：DNS 关闭、去广告关闭（只改默认值，设置页开关保留，想开随时手动开）
  五 其他：下载（含下载目录切换）、搜索增强、内置在线更新（主备双链）
  六 容错：切源后分类接口空/超时不再整排空白（白名单过滤空了回退全部，真没分类补一条「全部」）

不动：播放内核、播放器实现、任何解码逻辑。
"""
# ============================================================================
# ★ 版本记录 —— 想确认脚本有没有更新，只看两处：本表最上面一行 + VER 行
#   云端编译日志第一行会打印：脚本版本 · 总行数 · 文件指纹(前8位)
#   同一版本号而指纹不同 = 文件被改过；指纹也不同 = 换了另一个文件
# ============================================================================
# U129  MPV 内核：画面比例交给 MeasureHelper（keepaspect=no，裁剪/填充/16:9/原始 全部生效）；网速读 cache-speed，不再 0bps
# U135  直播内核也支持 MPV（解码列表第 4 项 + 低延迟直播参数）
# U143  自动内核：界面只剩「自动」，默认 EXO（起播快），失败自动换 MPV 并记住这条源（P2P/荐片不受影响）
# U142  内核合一：内置只留 MPV，IJK 连库带类型整体下线（-26MB），EXO 转隐形兜底；列表/循环/老配置全部归一（P2P 与荐片不走内核，未受影响）
# U141  MPV 稳定性：起播失败两次自救（退软解 → 重建降 vo=gpu → 才报错）；实例释放后留 10s 复用，切集/切内核不重建 gpu 上下文
# U140  切内核保留播放位置（不再从 0 重来）
# U139  MPV 手感：网速每轮刷新、sub-text 按需读、cache-pause 关掉提速
# U138  底栏「详情」保留并补图标
# U137  竖屏画面 contain 居中 + 竖屏 9 格钉死（按钮不再被刷出）
# U136  底栏固定（清外来按钮+占位不跳）；IJK 库探测兜底；外播回落 EXO
# U135  直播页放出 MPV 内核（候选列表 / 索引映射 / 自动换核）
# U134  播放页控件统一：音轨/视轨/解码按钮对 MPV 一并显示，视轨菜单接 MPV，解码档位同步
# U133  MPV 内嵌字幕接 APP 字幕层（sub-text 取文字，样式跟设置走）
# U132  MPV 一次到位：起播15s看门(失败自动回退)、软硬解跟随设置、缓冲/网络参数、音轨菜单(track-list)、内嵌字幕关
# U131  MPV 改由内核自排版（新增 AspectControlPlayer 接口，视图不再缩放）：修裁剪上黑边+底部被切/整体偏移
# U130  播放视图加 layout_gravity=center（修裁剪/填充「画面整体偏移」）
# U129  MPV：宽高/网速改主动轮询（修「比例全不生效 + 右上角恒 0bps」），cache-speed 取不到时退进程流量
# U128  IJK 的 libplayer.so 与 mpv 同名：改名 libijk_pl.so 并等长改写 SONAME（避免链接器按 soname 复用错库）
# U127  新增 MPV 内核（libmpv 0.5.1 / FFmpeg 7.1）：AV1 软解 + DoVi 映射，可选第三内核，失败自动回退 EXO
# U126  proguard 清掉旧 exoplayer2 keep/dontwarn 死规则，换 media3 兜底
# U125  解析缓存：同一线路同一地址 5 分钟内复用上次解析结果，省一次往返（只缓存成功）
# U124  源无分类时不再伪造「全部」分类（点进去必然空，容易被当成卡死），
#       改为弹一次「该源没返回分类，接口可能已失效」，真实分类存在时行为不变
# U123  修 Media3 闪退：布局 player_vod_control_view.xml 里还写着旧类
#       com.google.android.exoplayer2.ui.SubtitleView，点播放时 inflate 直接炸；
#       包名迁移范围从 java 扩到 res/layout 的 xml，并加全量核对
# U122  内核升级：ExoPlayer 2.19.1 → AndroidX Media3 1.8.0（换包名+改 6 处 API 形变），
#       compileSdk 35 / minSdk 21，aapt2 用 build-tools 内新版；本机实编译 release 通过
# U121  容错升级：配置内容体检（网页/错误页/空内容不算配置），坏了自动回退上次成功的缓存，
#       点播与直播两条链路都覆盖，不再白屏
# U120  运行时加固：配置解析失败带上原因；控制栏离开窗口时清空延迟任务队列
# U119  按你的要求把下载器的 UA 加回来（下载按钮走的 TkDownloader 仍需普通 UA，否则部分 CDN 直接 403）
# U118  下载器不再写 User-Agent（TK_UA 常量整段删除），只保留 Referer；
#       至此脚本里没有任何一处主动改写 UA
# U117  开关全部取消：30 个 OPT_* 一律写死，main() 只留无条件 _step(...)；
#       日志不再打印开关快照（没有开关可打印），产物与 U116 逐字节一致
# U116  剔掉全部关闭的开关：5 个 FEAT_* + 13 个 OPT_*（UA×3、Exo 折算、DNS、强起、看门狗、
#       广告重解析、暂停保活、渐变背板、层级守卫、投屏改名、首启配置、Exo 水位）连同死代码整段删除
# U115  开关审计：删掉两个死开关（06 描边撤销、21 合并源 ads，开着等于什么都不做）；
#       超时调优把 HTTP 读超时从 15s 还原成上游 30s，只保留建连 10s（15s 会掐断慢解析站）
# U114  彻底移除 UA 改动：Exo 空 UA 兜底关、订阅失败换浏览器 UA 关；网络层开关改名 OPT_NET_RETRY
# U113  IJK 解码线程按 CPU 核数自适应(2~4)；起播提示显示「域名 · HLS/直链/本地代理」
# U112  外播扩展：新增 mpv(15) + 「其他应用」系统选择(16)，共 9 个播放入口
# U111  Exo 深缓冲 20s/50s/1.5s/5s（抗速度忽高忽低），开关 OPT_EXO_BUFFER_DEEP
# U110  下载内核重写：ADM 式 4 段并发 + 断点续传 + 浏览器UA/Referer + 每段重试3次
# U109  Exo 水位回上游基线（修「播 1 秒就转圈」），原文提到的 OPT_EXO_BUFFER_TUNE 开关已在 U116 彻底删除
# U108  关闭全局 OkHttp UA 拦截器（它会把所有请求改成浏览器身份，害分类/缩略图/下载）
# U107  首次进播放页比例不对：首帧后有限次重排 + IJK 的 SAR 晚到补报一次
# U106  修编译错误：Fragment 里不能直接调 Activity 的 isInMultiWindowMode()
# U105  回桌面必须停声：只有分屏才继续播，其余一律 pause()
# U104  切源后首页分类空白兜底：白名单过滤空了回退全部 / 一条都没有补「全部」
# U103  精修去冗余：删死函数、死常量、死字符串、未用局部变量，产物逐字节不变
# U102  起播提速：IJK 探测 1s/1MB、换线兜底 22s→15s（Exo 水位改动 U109 已回退）
# U101  修默认值判据：去广告/DNS 只改默认，不动设置页已有开关
# U100  订阅拉取：默认 okhttp 身份，失败换浏览器 UA 只重试一次（不循环）
# ----------------------------------------------------------------------------
# 更早版本见文件内各 apply_xxx() 的 docstring 开头 U 编号注释。
# ============================================================================
import base64
import hashlib
import re

HTVO_XML = ('<vector xmlns:android="http://schemas.android.com/apk/res/android"'
            ' android:width="23dp" android:height="23dp"'
            ' android:viewportWidth="24" android:viewportHeight="24">'
            # 旋屏（屏显）图标原来是满幅绘制（0-24 全占），实测比同排图标大一圈，
            # 整体缩到 88%：画布里留出呼吸位，视觉大小和其它图标齐平。
            '<group android:pivotX="12.0" android:pivotY="12.0"'
            ' android:scaleX="0.88" android:scaleY="0.88">'
            '<path android:pathData="M16.48 2.52c3.27 1.55 5.61 4.72 5.97 8.48h1.5C23.44 4.84 18.29 0 12 0l-.66.03 3.81 3.81 1.33-1.32z" android:fillColor="#FFFFFF" android:strokeColor="#FFFFFF" android:strokeWidth="0.6" android:strokeLineJoin="round"/>'
            '<path android:pathData="M10.23 1.75c-.59-.59-1.54-.59-2.12 0L1.75 8.11c-.59.59-.59 1.54 0 2.12l12.02 12.02c.59.59 1.54.59 2.12 0l6.36-6.36c.59-.59.59-1.54 0-2.12L10.23 1.75m4.6 19.44L2.81 9.17l6.36-6.36 12.02 12.02-6.36 6.36z" android:fillColor="#FFFFFF" android:strokeColor="#FFFFFF" android:strokeWidth="0.6" android:strokeLineJoin="round"/>'
            '<path android:pathData="M7.52 22.25C4.25 19.94 1.91 16.76 1.55 13H.05C.56 19.16 5.71 24 12 24l.66-.03-3.81-3.81-1.33 1.32z" android:fillColor="#FFFFFF" android:strokeColor="#FFFFFF" android:strokeWidth="0.6" android:strokeLineJoin="round"/>'
            '</group></vector>')

ICONS = {'htov': HTVO_XML, 'v_prev': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="11.950" android:pivotY="10.575" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.050" android:translateY="1.425"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.826" android:scaleY="1.826"\n        android:translateX="-0.045" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M7,6c0.55,0 1,0.45 1,1v10c0,0.55 -0.45,1 -1,1s-1,-0.45 -1,-1L6,7c0,-0.55 0.45,-1 1,-1zM10.66,12.82l5.77,4.07c0.66,0.47 1.58,-0.01 1.58,-0.82L18.01,7.93c0,-0.81 -0.91,-1.28 -1.58,-0.82l-5.77,4.07c-0.57,0.4 -0.57,1.24 0,1.64z"/></group></group></vector>', 'v_next': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.600" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="1.400"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.833" android:scaleY="1.833"\n        android:translateX="0.0" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M7.58,16.89l5.77,-4.07c0.56,-0.4 0.56,-1.24 0,-1.63L7.58,7.11C6.91,6.65 6,7.12 6,7.93v8.14c0,0.81 0.91,1.28 1.58,0.82zM16,7v10c0,0.55 0.45,1 1,1s1,-0.45 1,-1V7c0,-0.55 -0.45,-1 -1,-1s-1,0.45 -1,1z"/></group></group></vector>', 'v_replay': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="11.975" android:pivotY="10.575" android:scaleX="0.9929" android:scaleY="0.9929" android:translateX="0.025" android:translateY="1.425"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.136" android:scaleY="1.136"\n        android:translateX="-0.057" android:translateY="-1.123"><path android:fillColor="@android:color/white" android:pathData="M12,5V2.21c0,-0.45 -0.54,-0.67 -0.85,-0.35l-3.8,3.79c-0.2,0.2 -0.2,0.51 0,0.71l3.79,3.79c0.32,0.31 0.86,0.09 0.86,-0.36V7c3.73,0 6.68,3.42 5.86,7.29 -0.47,2.27 -2.31,4.1 -4.57,4.57 -3.57,0.75 -6.75,-1.7 -7.23,-5.01 -0.07,-0.48 -0.49,-0.85 -0.98,-0.85 -0.6,0 -1.08,0.53 -1,1.13 0.62,4.39 4.8,7.64 9.53,6.72 3.12,-0.61 5.63,-3.12 6.24,-6.24C20.84,9.48 16.94,5 12,5z"/></group></group></vector>', 'v_replay_play': '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n    android:width="26dp" android:height="26dp"\n    android:viewportWidth="24" android:viewportHeight="24"\n    android:tint="#FFFFFF"><group android:pivotX="11.925" android:pivotY="10.875" android:scaleX="1.1382" android:scaleY="1.1382" android:translateX="0.075" android:translateY="1.125"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.136" android:scaleY="1.136"\n        android:translateX="-0.057" android:translateY="-1.123"><path android:strokeColor="@android:color/white" android:strokeWidth="2.2" android:fillColor="@android:color/transparent" android:pathData="M12,5 A7,7 0 1 1 11.99,5"/><path android:fillColor="@android:color/white" android:pathData="M9.85,8.4 L16.25,12.0 L9.85,15.6 Z"/></group></group></vector>', 'v_aspect': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.175" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="1.825"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.0" android:scaleY="1.0"\n        android:translateX="0.0" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M18,12c-0.55,0 -1,0.45 -1,1v2h-2c-0.55,0 -1,0.45 -1,1s0.45,1 1,1h3c0.55,0 1,-0.45 1,-1v-3c0,-0.55 -0.45,-1 -1,-1zM7,9h2c0.55,0 1,-0.45 1,-1s-0.45,-1 -1,-1L6,7c-0.55,0 -1,0.45 -1,1v3c0,0.55 0.45,1 1,1s1,-0.45 1,-1L7,9zM21,3L3,3c-1.1,0 -2,0.9 -2,2v14c0,1.1 0.9,2 2,2h18c1.1,0 2,-0.9 2,-2L23,5c0,-1.1 -0.9,-2 -2,-2zM20,19.01L4,19.01c-0.55,0 -1,-0.45 -1,-1L3,5.99c0,-0.55 0.45,-1 1,-1h16c0.55,0 1,0.45 1,1v12.02c0,0.55 -0.45,1 -1,1z"/></group></group></vector>', 'v_ffwd': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.175" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="1.825"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.309" android:scaleY="1.309"\n        android:translateX="-0.523" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M5.58,16.89l5.77,-4.07c0.56,-0.4 0.56,-1.24 0,-1.63L5.58,7.11C4.91,6.65 4,7.12 4,7.93v8.14c0,0.81 0.91,1.28 1.58,0.82zM13,7.93v8.14c0,0.81 0.91,1.28 1.58,0.82l5.77,-4.07c0.56,-0.4 0.56,-1.24 0,-1.63l-5.77,-4.07c-0.67,-0.47 -1.58,0 -1.58,0.81z"/></group></group></vector>', 'v_type': '<vector android:height="26dp"\n    android:tint="#FFFFFF"\n    android:viewportHeight="24"\n    android:viewportWidth="24"\n    android:width="26dp"\n    xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.175" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="1.825"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.0" android:scaleY="1.0"\n        android:translateX="0.0" android:translateY="-1.833"><path\n        android:fillColor="@android:color/white"\n        android:pathData="M21,3L3,3c-1.11,0 -2,0.89 -2,2v12c0,1.1 0.89,2 2,2h5v2h8v-2h5c1.1,0 1.99,-0.9 1.99,-2L23,5c0,-1.11 -0.9,-2 -2,-2zM21,17L3,17L3,5h18v12zM16,11l-7,4L9,7z" /></group></group></vector>', 'v_subtitle': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.175" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="1.825"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.1" android:scaleY="1.1"\n        android:translateX="0.0" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M20,4L4,4c-1.1,0 -2,0.9 -2,2v12c0,1.1 0.9,2 2,2h16c1.1,0 2,-0.9 2,-2L22,6c0,-1.1 -0.9,-2 -2,-2zM4,12h4v2L4,14v-2zM14,18L4,18v-2h10v2zM20,18h-4v-2h4v2zM20,14L10,14v-2h10v2z"/></group></group></vector>', 'v_audio': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.600" android:scaleX="0.9906" android:scaleY="0.9906" android:translateX="0.000" android:translateY="1.400"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.222" android:scaleY="1.222"\n        android:translateX="0.0" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M12,5v8.55c-0.94,-0.54 -2.1,-0.75 -3.33,-0.32 -1.34,0.48 -2.37,1.67 -2.61,3.07 -0.46,2.74 1.86,5.08 4.59,4.65 1.96,-0.31 3.35,-2.11 3.35,-4.1V7h2c1.1,0 2,-0.9 2,-2s-0.9,-2 -2,-2h-2c-1.1,0 -2,0.9 -2,2z"/></group></group></vector>', 'v_danmu': '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n    android:width="26dp"\n    android:height="26dp"\n    android:viewportWidth="436"\n    android:viewportHeight="419"><group android:pivotX="218.000" android:pivotY="185.058" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="24.442"><group android:pivotX="218.0" android:pivotY="209.5"\n        android:scaleX="0.916" android:scaleY="0.916"\n        android:translateX="0.0" android:translateY="-25.507"><path\n      android:pathData="M322.65,272.14L274.13,272.14L274.13,290.36L328.16,290.36L328.16,318.2L274.13,318.2L274.13,347.96L242.96,347.96L242.96,318.2L188.7,318.2L188.7,290.36L242.96,290.36L242.96,272.14L194.21,272.14L194.21,147.1L216.3,147.1L209.39,129.82L238.16,129.82L245.13,147.1L271.73,147.1L278.7,129.82L307.53,129.82L300.32,147.1L322.88,147.1L322.65,272.14ZM115.05,189.58L152.26,189.58L152.26,164.62L110.25,164.62L110.25,135.09L182.96,135.09L182.96,218.35L143.59,218.35L142.18,244.78L184.66,244.78L177.92,347.02L117.22,347.02L117.22,316.79L148.39,316.79L151.79,273.55L110.25,273.55L115.05,189.58ZM244.89,243.08L244.89,223.16L222.81,223.16L222.81,243.08L244.89,243.08ZM244.89,195.79L244.89,176.11L222.81,176.11L222.81,195.79L244.89,195.79ZM294.06,243.08L294.06,223.16L272.02,223.16L272.02,243.08L294.06,243.08ZM294.06,195.79L294.06,176.11L272.02,176.11L272.02,195.79L294.06,195.79Z"\n      android:fillColor="#FFFFFF"\n      android:fillType="evenOdd"/><path\n      android:pathData="M20.27,79.27Q0.5,99.04 0.5,127L0.5,351Q0.5,378.96 20.27,398.73Q40.04,418.5 68,418.5L368,418.5Q395.96,418.5 415.73,398.73Q435.5,378.96 435.5,351L435.5,127Q435.5,99.04 415.73,79.27Q395.96,59.5 368,59.5L68,59.5Q40.04,59.5 20.27,79.27ZM35.5,351L35.5,127Q35.5,113.54 45.02,104.02Q54.54,94.5 68,94.5L368,94.5Q381.46,94.5 390.98,104.02Q400.5,113.54 400.5,127L400.5,351Q400.5,364.46 390.98,373.98Q381.46,383.5 368,383.5L68,383.5Q54.54,383.5 45.02,373.98Q35.5,364.46 35.5,351Z"\n      android:strokeLineJoin="miter"\n      android:strokeWidth="35"\n      android:fillColor="#FCFCFC"\n      android:fillType="evenOdd"\n      android:strokeLineCap="butt"/><path\n      android:pathData="M208.26,55.63L128.98,0.62L109.02,29.38L188.31,84.39Q201.24,93.36 216.98,93.4Q232.71,93.44 245.69,84.53L325.91,29.42L306.09,0.57L225.87,55.68Q221.89,58.41 217.06,58.4Q212.23,58.39 208.26,55.63Z"\n      android:strokeLineJoin="miter"\n      android:strokeWidth="35"\n      android:fillColor="#FFFFFF"\n      android:fillType="evenOdd"\n      android:strokeLineCap="butt"/></group></group></vector>', 'v_back': '<vector android:autoMirrored="true" android:height="26dp"\n    android:tint="#FFFFFF" android:viewportHeight="24"\n    android:viewportWidth="24" android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.575" android:scaleX="0.9929" android:scaleY="0.9929" android:translateX="0.000" android:translateY="1.425"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.169" android:scaleY="1.169"\n        android:translateX="0.468" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M16.62,2.99c-0.49,-0.49 -1.28,-0.49 -1.77,0L6.54,11.3c-0.39,0.39 -0.39,1.02 0,1.41l8.31,8.31c0.49,0.49 1.28,0.49 1.77,0s0.49,-1.28 0,-1.77L9.38,12l7.25,-7.25c0.48,-0.48 0.48,-1.28 -0.01,-1.76z"/></group></group></vector>', 'ic_clock': '<vector android:height="26dp" android:tint="#FFFFFF"\n    android:viewportHeight="24" android:viewportWidth="24"\n    android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="12.000" android:pivotY="10.600" android:scaleX="0.9906" android:scaleY="0.9906" android:translateX="-0.000" android:translateY="1.400"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.047" android:scaleY="1.047"\n        android:translateX="-0.262" android:translateY="-1.31"><path\n        android:fillColor="@android:color/white"\n        android:pathData="M11,8H13V14H11V8M12,20C8.13,20 5,16.87 5,13S8.13,6 12,6 19,9.13 19,13C19.7,13 20.36,13.13 21,13.35C21,13.23 21,13.12 21,13C21,10.88 20.26,8.93 19.03,7.39L20.45,5.97C20,5.46 19.55,5 19.04,4.56L17.62,6C16.07,4.74 14.12,4 12,4C7.03,4 3,8.03 3,13S7.03,22 12,22C12.59,22 13.16,21.94 13.71,21.83C13.4,21.25 13.18,20.6 13.08,19.91C12.72,19.96 12.37,20 12,20M15,1H9V3H15V1M16.5,16.5V21.5H21.5V16.5H16.5Z"/></group></group></vector>', 'play_skip': '<vector android:height="26dp" android:viewportHeight="1000"\n    android:viewportWidth="1000" android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><group android:pivotX="500.000" android:pivotY="423.958" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="76.042"><group android:pivotX="500.0" android:pivotY="500.0"\n        android:scaleX="0.932" android:scaleY="0.932"\n        android:translateX="0.0" android:translateY="-76.375"><path android:fillColor="#FFFFFFFF" android:pathData="M10,499.5c0,301.7 0.3,319.9 4.5,316.5C24,808.3 345.7,501.9 345.7,500.3c0,-0.8 -75.3,-73.4 -167.7,-161.1L10,179.6L10,499.5z"/><path android:fillColor="#FFFFFFFF" android:pathData="M414.1,498.9c0,203.1 1.1,319.9 2.6,319.4c2.6,-0.8 335.5,-316.2 335.5,-318c0,-0.5 -234,-223.5 -328.1,-312.5l-10,-9.3L414.1,498.9z"/><path android:fillColor="#FFFFFFFF" android:pathData="M820.9,500.5l0,321l84.5,-0L990,821.5L990,500.5l0,-320.9l-84.5,-0l-84.5,-0L820.9,500.5z"/></group></group></vector>', 'tk_unlock': '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n    android:width="26dp"\n    android:height="26dp"\n    android:tint="#FFFFFF"\n    android:viewportWidth="24"\n    android:viewportHeight="24"><group android:pivotX="12.000" android:pivotY="10.600" android:scaleX="0.9906" android:scaleY="0.9906" android:translateX="-0.000" android:translateY="1.400"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.047" android:scaleY="1.047"\n        android:translateX="0.0" android:translateY="-1.31"><path\n        android:fillColor="@android:color/white"\n        android:pathData="M18,8h-1L17,6c0,-2.76 -2.24,-5 -5,-5S7,3.24 7,6h2c0,-1.66 1.34,-3 3,-3s3,1.34 3,3v2L6,8c-1.1,0 -2,0.9 -2,2v10c0,1.1 0.9,2 2,2h12c1.1,0 2,-0.9 2,-2L20,10c0,-1.1 -0.9,-2 -2,-2zM18,20L6,20L6,10h12v10zM12,17c1.1,0 2,-0.9 2,-2s-0.9,-2 -2,-2 -2,0.9 -2,2 0.9,2 2,2z" /></group></group></vector>', 'v_cast': '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n    android:width="26dp" android:height="26dp"\n    android:viewportWidth="24" android:viewportHeight="24"\n    android:tint="#FFFFFF"><group android:pivotX="12.000" android:pivotY="10.175" android:scaleX="0.9545" android:scaleY="0.9545" android:translateX="0.000" android:translateY="1.825"><group android:pivotX="12.0" android:pivotY="12.0"\n        android:scaleX="1.0" android:scaleY="1.0"\n        android:translateX="0.0" android:translateY="-1.833"><path android:fillColor="@android:color/white" android:pathData="M1,18v3h3c0,-1.66 -1.34,-3 -3,-3zM1,14v2c2.76,0 5,2.24 5,5h2c0,-3.87 -3.13,-7 -7,-7zM1,10v2c4.97,0 9,4.03 9,9h2c0,-6.08 -4.93,-11 -11,-11zM21,3L3,3c-1.1,0 -2,0.9 -2,2v3h2L3,5h18v14h-7v2h7c1.1,0 2,-0.9 2,-2L23,5c0,-1.1 -0.9,-2 -2,-2z"/></group></group></vector>', 'tk_space': '<vector xmlns:android="http://schemas.android.com/apk/res/android"\n    android:width="26dp" android:height="26dp"\n    android:viewportWidth="26" android:viewportHeight="26"><path android:fillColor="#00000000" android:pathData="M0,0 L26,0 L26,26 L0,26 Z" /></vector>', 'v_more': '<vector android:height="26dp" android:tint="#FFFFFF" android:viewportHeight="24" android:viewportWidth="24" android:width="26dp" xmlns:android="http://schemas.android.com/apk/res/android"><path android:fillColor="@android:color/white" android:pathData="M12,8c1.1,0 2,-0.9 2,-2s-0.9,-2 -2,-2 -2,0.9 -2,2 0.9,2 2,2zM12,10c-1.1,0 -2,0.9 -2,2s0.9,2 2,2 2,-0.9 2,-2 -0.9,-2 -2,-2zM12,16c-1.1,0 -2,0.9 -2,2s0.9,2 2,2 2,-0.9 2,-2 -0.9,-2 -2,-2z"/></vector>'}


import glob
import os
import re
import shutil
import sys
import time
import traceback
import xml.etree.ElementTree as ET

SRC = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else '.')
DEF_URL = sys.argv[2] if len(sys.argv) > 2 else ''
APP_NAME = (sys.argv[3] if len(sys.argv) > 3 else '').strip() or 'NZ'

VER = 'VER-20261203-U143'   # 每改一次脚本必须同步这里（云端日志/排障只认它）

# ============ 固定改动清单（U117 起：不再有开关，全部写死）============
# 下面这些改动每次都无条件执行，生成结果与 U116 全开时完全一致：
#   界面：底栏图标/文字(上集 下集 旋屏 EXO)、单份控制布局、应用名 NZ、NZ 启动图标、
#         顶栏去底板、顶/底半透明渐变底板、尺寸静态化、片头片尾对齐、底栏 20 格白名单、行距贴边
#   下载：底栏下载按钮 + 选集弹窗 + 串行队列、ADM 式分段下载内核、设置页下载位置
#   找片：搜索每批 10 源、解析失败换解析器重试
#   播放：画面比例修复（填充档 + IJK 按 SAR 折算）、首帧比例补刷、IJK 探测 1s/1MB、
#         IJK 线程按核数、Exo 深缓冲 20/50/1.5/5、起播显示「域名·类型」、mpv + 其他应用外播
#   其它：弹幕透明度/双击、屏显默认关、去广告默认关、超时分层、连接重试+BOM 剥离、在线更新
# 想撤掉某一项，直接删掉 main() 里对应的 _step(...) 那一行，或注释掉它。
# 内置更新信息（直接打包进 APP，不再依赖外部 update.json 清单）：主链接 + 备用链接两条，主链失败自动切备用。
# 发新版时改这几项即可：
#   UPDATE_VERSION_CODE 必须大于手机上当前安装包的 versionCode，否则提示「已是最新版本」；
#   UPDATE_APK_URL / UPDATE_BACKUP_URL 换成新包直链，两条文件名保持一致；备用链留空则只走主链。
UPDATE_VERSION_CODE = 112
UPDATE_VERSION_NAME = '1.1.2'
UPDATE_NOTE = '起播提速：IJK 探测 1s、Exo 水位收紧、死线路 15s 换线；订阅 okhttp 优先失败换浏览器 UA 重试一次；DNS 与去广告默认关闭（设置里可手动开）。'
UPDATE_APK_URL = 'https://raw.githubusercontent.com/nzsm/tv-build/main/apk/TVBox_release-python64_20261128-0026.apk'
UPDATE_BACKUP_URL = 'https://nzsm.github.io/tv-build/apk/TVBox_release-python64_20261128-0026.apk'
LAYOUT = 'app/src/main/res/layout/player_vod_control_view.xml'
VOD = 'app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java'
PLAYER_HELPER = 'app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java'

A = '{http://schemas.android.com/apk/res/android}'
NS = 'http://schemas.android.com/apk/res/android'

ICON_SIZE = '23dp'      # 图标位高度（26 → 23，整体缩 3dp）
TEXT_SIZE = '8dp'       # 汉字（10 → 8）
PAD_LR = '6dp'          # 每个按钮左右内边距 → 相邻 12dp ≈ 半个图标
PAD_TB = '10dp'

RENAME = {'play_pre': '上集', 'play_next': '下集', 'landscape_portrait': '旋屏',
          'play_player': 'EXO'}

BTN_ICON = {
    'play_pre': 'v_prev',
    'play_next': 'v_next',
    'play_retry': 'v_replay_play',
    'play_refresh': 'v_replay',
    'play_scale': 'v_aspect',
    'play_speed': 'v_ffwd',
    'play_player': 'v_type',
    'play_ijk': 'tk_space',
    'play_time_reset': 'play_skip',
    'play_cast': 'v_cast',
    'zimu_select': 'v_subtitle',
    'audio_track_select': 'v_audio',
    'danmu_setting': 'v_danmu',
    'landscape_portrait': 'htov',
    'screen_display': 'ic_clock',
    'play_more': 'v_more',
}


TK_DL_DIALOG = r"""    // 底栏「下载」：复用 TkDownloadPicker 选集框（详情页「下载」按钮同一套）
    public void tkShowDownloadDialog() {
        try {
            com.github.tvbox.osc.util.TkDownloadPicker.show(requireContext(), mVodInfo);
        } catch (Throwable ignored) {
        }
    }
"""


TK_URL_MEMO_JAVA = r'''package com.github.tvbox.osc.util;

import com.github.tvbox.osc.bean.VodInfo;
import com.orhanobut.hawk.Hawk;

import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;

/**
 * 记住每一集的真实播放地址。
 * 播放页每次拿到真正的 m3u8/mp4（直链，或网页源嗅探出来的那条）就存一笔，
 * 之后在详情页选下载时直接拿来用，不必为了下这一集专门去播放一遍。
 */
public class TkUrlMemo {

    private static final String TAG = "tkum_";
    private static final String ORDER_KEY = "tkum_order";
    private static final int MEMO_MAX = 200;

    private static String md5(String s) {
        try {
            MessageDigest md = MessageDigest.getInstance("MD5");
            byte[] b = md.digest(s.getBytes("UTF-8"));
            StringBuilder sb = new StringBuilder();
            for (int i = 0; i < b.length; i++) {
                sb.append(String.format("%02x", b[i]));
            }
            return sb.toString();
        } catch (Throwable t) {
            return String.valueOf(s.hashCode());
        }
    }

    private static String epName(VodInfo v, int idx) {
        try {
            List<VodInfo.VodSeries> eps = v.seriesMap == null ? null : v.seriesMap.get(v.playFlag);
            if (eps != null && idx >= 0 && idx < eps.size() && eps.get(idx) != null) {
                return eps.get(idx).name == null ? "" : eps.get(idx).name;
            }
        } catch (Throwable ignored) {
        }
        return "";
    }

    private static String key(VodInfo v, int idx) {
        if (v == null) return null;
        return TAG + md5(v.id + "|" + v.playFlag + "|" + epName(v, idx));
    }

    /** 播放页拿到地址时调用：按当前集写一笔；超过上限淘汰最旧，避免 Hawk 只增不涨。 */
    public static void remember(VodInfo v, String url) {
        try {
            if (v == null || url == null || url.length() < 10) return;
            if (!url.startsWith("http")) return;
            if (url.contains("127.0.0.1") || url.contains("localhost")) return;
            String k = key(v, v.playIndex);
            if (k == null) return;
            Hawk.put(k, url);
            List<String> order = Hawk.get(ORDER_KEY, new ArrayList<String>());
            if (order == null) order = new ArrayList<String>();
            order.remove(k);
            order.add(k);
            while (order.size() > MEMO_MAX) {
                String old = order.remove(0);
                if (old != null) Hawk.delete(old);
            }
            Hawk.put(ORDER_KEY, order);
        } catch (Throwable ignored) {
        }
    }

    /** 详情页按集号取。 */
    public static String get(VodInfo v, int idx) {
        try {
            String k = key(v, idx);
            if (k == null) return "";
            String r = Hawk.get(k, "");
            return r == null ? "" : r;
        } catch (Throwable t) {
            return "";
        }
    }
}
'''

TK_DL_PICKER_JAVA = r'''package com.github.tvbox.osc.util;

import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.text.TextUtils;
import android.widget.Toast;

import com.github.tvbox.osc.bean.VodInfo;

import java.util.List;

/**
 * 选集下载框：播放页底栏「下载」和详情页「下载」按钮共用。
 * 直链直接可下；网页源只要之前播放过一集（TkUrlMemo 记下了真实地址）也能下。
 */
public class TkDownloadPicker {

    public static boolean isDirect(String u) {
        if (TextUtils.isEmpty(u)) return false;
        String s = u.trim().toLowerCase();
        if (!s.startsWith("http")) return false;
        return s.contains(".m3u8") || s.contains(".mp4") || s.contains(".mkv")
                || s.contains(".avi") || s.contains(".flv") || s.contains(".ts")
                || s.contains(".m4v") || s.contains(".mov") || s.contains(".wmv")
                || s.contains(".mp3");
    }

    public static void show(final Context ctx, final VodInfo v) {
        if (ctx == null || v == null) return;
        if (v.seriesMap == null || TextUtils.isEmpty(v.playFlag)) {
            Toast.makeText(ctx, "先选一条线路（等详情加载完）再下载", Toast.LENGTH_SHORT).show();
            return;
        }
        final List<VodInfo.VodSeries> eps;
        try {
            eps = v.seriesMap.get(v.playFlag);
        } catch (Throwable t) {
            return;
        }
        if (eps == null || eps.isEmpty()) {
            Toast.makeText(ctx, "这条线路没有集数", Toast.LENGTH_SHORT).show();
            return;
        }
        final int n = eps.size();
        final boolean[] ok = new boolean[n];
        final String[] real = new String[n];
        final boolean[] sel = new boolean[n];
        final String[] labels = new String[n];
        final String base = TextUtils.isEmpty(v.name) ? "下载" : v.name;
        int cur = v.playIndex;
        if (cur < 0) cur = 0;
        if (cur >= n) cur = n - 1;
        for (int i = 0; i < n; i++) {
            VodInfo.VodSeries vs = eps.get(i);
            String name = (vs == null || TextUtils.isEmpty(vs.name)) ? ("第" + (i + 1) + "集") : vs.name;
            String u = vs == null || vs.url == null ? "" : vs.url.trim();
            if (isDirect(u)) {
                ok[i] = true;
                real[i] = u;
                labels[i] = name;
            } else {
                String memo = TkUrlMemo.get(v, i);
                if (!TextUtils.isEmpty(memo)) {
                    ok[i] = true;
                    real[i] = memo;
                    labels[i] = name + "   （用记住的地址）";
                } else {
                    labels[i] = name + "   （网页源，先点开这集再回来下）";
                }
            }
            sel[i] = ok[i] && i == cur;
        }
        new AlertDialog.Builder(ctx)
                .setTitle(base + "：选要下载的集（可多选）")
                .setMultiChoiceItems(labels, sel, new DialogInterface.OnMultiChoiceClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int which, boolean isChecked) {
                        sel[which] = isChecked;
                    }
                })
                .setPositiveButton("开始下载", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int which) {
                        int added = 0;
                        int skip = 0;
                        for (int i = 0; i < n; i++) {
                            if (!sel[i]) continue;
                            if (!ok[i] || TextUtils.isEmpty(real[i])) {
                                skip++;
                                continue;
                            }
                            VodInfo.VodSeries vs = eps.get(i);
                            String nm = (vs == null || TextUtils.isEmpty(vs.name)) ? ("第" + (i + 1) + "集") : vs.name;
                            TkDownloader.enqueue(ctx, real[i], base + "_" + nm);
                            added++;
                        }
                        if (added > 0) {
                            Toast.makeText(ctx, "已排 " + added + " 个" + (skip > 0 ? "，另有 " + skip + " 个要先进播放页" : ""), Toast.LENGTH_LONG).show();
                        } else {
                            Toast.makeText(ctx, "选中的都下不了：网页源要先点开那一集", Toast.LENGTH_LONG).show();
                        }
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }
}
'''

TK_DL_CENTER_JAVA = r'''package com.github.tvbox.osc.util;

import android.os.Handler;
import android.os.Looper;
import android.view.View;
import android.widget.TextView;

/**
 * 详情页「下载」按钮的状态显示：没任务时是「下载」，一开始下载就变成「下载 3/10」，
 * 有失败的会在后面挂「失败N」。长按按钮弹出下载列表，能看到每集的排队/百分比/完成/失败原因。
 * 轮询回调在控件脱离窗口时移除，避免页面销毁后仍空转、持有已销毁的 View/Context。
 */
public class TkDownloadCenter {

    private static final java.util.WeakHashMap<TextView, Boolean> BOUND =
            new java.util.WeakHashMap<TextView, Boolean>();

    public static void bind(final TextView tv) {
        if (tv == null) return;
        try {
            if (BOUND.containsKey(tv)) return;
            BOUND.put(tv, Boolean.TRUE);
        } catch (Throwable ignored) {
        }
        try {
            tv.setOnLongClickListener(new View.OnLongClickListener() {
                @Override
                public boolean onLongClick(View v) {
                    TkDownloader.showList(v.getContext());
                    return true;
                }
            });
        } catch (Throwable ignored) {
        }
        final Handler h = new Handler(Looper.getMainLooper());
        final Runnable[] r = new Runnable[1];
        r[0] = new Runnable() {
            @Override
            public void run() {
                try {
                    String s = TkDownloader.label();
                    if (!s.contentEquals(tv.getText())) tv.setText(s);
                    h.postDelayed(r[0], 1000);
                } catch (Throwable ignored) {
                }
            }
        };
        // 控件脱离窗口（详情页关闭）时停掉轮询；重新附着再恢复
        tv.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener() {
            @Override
            public void onViewAttachedToWindow(View v) {
                h.post(r[0]);
            }
            @Override
            public void onViewDetachedFromWindow(View v) {
                h.removeCallbacks(r[0]);
            }
        });
        if (tv.isAttachedToWindow()) h.post(r[0]);
    }
}
'''

TK_UPDATER_JAVA = r'''package com.github.tvbox.osc.util;

import android.app.AlertDialog;
import android.content.Context;
import android.content.DialogInterface;
import android.content.Intent;
import android.content.pm.PackageInfo;
import android.net.Uri;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.text.TextUtils;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import androidx.core.content.FileProvider;

import java.io.File;
import java.io.FileOutputStream;
import java.io.InputStream;
import java.util.concurrent.TimeUnit;

import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;

/**
 * 在线更新：关于页手动点「检查更新」→ 内置版本号与本机对比 → 弹窗确认 →
 * 后台下载 APK 到私有 cache → FileProvider 调系统安装器。主链接失败自动切备用链接。
 * 版本信息与两条链路在编译期由脚本写入，任何异常只提示不崩。
 */
public class TkUpdater {

    private static final int NEW_CODE = %UPDATE_VERSION_CODE%;
    private static final String NEW_NAME = "%UPDATE_VERSION_NAME%";
    private static final String NEW_NOTE = "%UPDATE_NOTE%";
    private static final String URL_MAIN = "%UPDATE_APK_URL%";
    private static final String URL_BACKUP = "%UPDATE_BACKUP_URL%";

    private static final OkHttpClient CLIENT = new OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .followRedirects(true)
            .build();

    private static final Handler UI = new Handler(Looper.getMainLooper());
    private static volatile Thread dlThread = null;

    public static void check(final Context ctx) {
        if (ctx == null) return;
        final Context app = ctx.getApplicationContext();
        if (TextUtils.isEmpty(URL_MAIN)) {
            Toast.makeText(app, "更新地址未配置", Toast.LENGTH_SHORT).show();
            return;
        }
        if (NEW_CODE <= currentCode(app)) {
            Toast.makeText(app, "已是最新版本", Toast.LENGTH_SHORT).show();
            return;
        }
        showUpdateConfirm(app, NEW_NAME, NEW_NOTE, URL_MAIN, URL_BACKUP);
    }

    private static int currentCode(Context c) {
        try {
            PackageInfo pi = c.getPackageManager().getPackageInfo(c.getPackageName(), 0);
            return pi == null ? 0 : pi.versionCode;
        } catch (Throwable t) {
            return 0;
        }
    }

    private static void showUpdateConfirm(final Context app, String name, String note, final String url, final String backupUrl) {
        String msg = TextUtils.isEmpty(note) ? ("新版本 " + name) : ("版本 " + name + "\n\n" + note);
        new AlertDialog.Builder(app)
                .setTitle("发现新版本")
                .setMessage(msg)
                .setPositiveButton("立即更新", new DialogInterface.OnClickListener() {
                    @Override
                    public void onClick(DialogInterface d, int w) {
                        startDownload(app, url, backupUrl);
                    }
                })
                .setNegativeButton("取消", null)
                .show();
    }

    private static void startDownload(final Context app, String url, String backupUrl) {
        // 重入拦截：已有更新在下载时，重复点击不再起第二个线程写同一个包
        if (dlThread != null && dlThread.isAlive()) {
            Toast.makeText(app, "已有更新正在下载，请稍候", Toast.LENGTH_SHORT).show();
            return;
        }
        // Android 8+：先确认是否有「安装未知应用」权限，没有就跳设置页引导。
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && !app.getPackageManager().canRequestPackageInstalls()) {
            try {
                Intent i = new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + app.getPackageName()));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                app.startActivity(i);
                Toast.makeText(app, "请先允许安装未知应用，再回来点更新", Toast.LENGTH_LONG).show();
                return;
            } catch (Throwable ignored) {
                // 个别 ROM 没有该页面，继续往下走下载，安装时系统会再拦一次
            }
        }
        final AlertDialog[] pg = new AlertDialog[1];
        final ProgressBar bar = new ProgressBar(app, null, android.R.attr.progressBarStyleHorizontal);
        final TextView tip = new TextView(app);
        final LinearLayout box = new LinearLayout(app);
        box.setOrientation(LinearLayout.VERTICAL);
        int pad = (int) (16 * app.getResources().getDisplayMetrics().density);
        box.setPadding(pad, pad, pad, pad);
        box.addView(tip);
        box.addView(bar);
        bar.setMax(100);
        UI.post(new Runnable() {
            @Override
            public void run() {
                try {
                    pg[0] = new AlertDialog.Builder(app)
                            .setTitle("下载更新")
                            .setView(box)
                            .setCancelable(false)
                            .setNegativeButton("取消", new DialogInterface.OnClickListener() {
                                @Override
                                public void onClick(DialogInterface d, int w) {
                                    if (dlThread != null) dlThread.interrupt();
                                }
                            })
                            .show();
                    tip.setText("准备下载…");
                } catch (Throwable ignored) {
                }
            }
        });

        dlThread = new Thread(new Runnable() {
            @Override
            public void run() {
                File out = new File(app.getCacheDir(), "tk_update.apk");
                java.util.List<String> urls = new java.util.ArrayList<String>();
                if (!TextUtils.isEmpty(url)) urls.add(url);
                if (!TextUtils.isEmpty(backupUrl)) urls.add(backupUrl);
                String lastErr = null;
                boolean ok = false;
                for (int slot = 0; slot < urls.size(); slot++) {
                    String u = urls.get(slot);
                    InputStream in = null;
                    FileOutputStream fos = null;
                    Response resp = null;
                    try {
                        if (out.exists()) out.delete();
                        Request req = new Request.Builder().url(u).get().build();
                        resp = CLIENT.newCall(req).execute();
                        if (resp == null || !resp.isSuccessful() || resp.body() == null) {
                            throw new Exception("网络异常");
                        }
                        final long total = resp.body().contentLength();
                        in = resp.body().byteStream();
                        fos = new FileOutputStream(out);
                        byte[] buf = new byte[8192];
                        long done = 0;
                        int n;
                        final int fSlot = slot;
                        while ((n = in.read(buf)) != -1) {
                            if (Thread.interrupted()) throw new Exception("已取消");
                            fos.write(buf, 0, n);
                            done += n;
                            if (total > 0) {
                                final int pct = (int) (done * 100 / total);
                                UI.post(new Runnable() {
                                    @Override
                                    public void run() {
                                        if (pg[0] != null) {
                                            bar.setProgress(pct);
                                            tip.setText((fSlot == 0 ? "下载中 " : "备用下载中 ") + pct + "%");
                                        }
                                    }
                                });
                            }
                        }
                        fos.flush();
                        if (!out.exists() || out.length() < 1024) throw new Exception("安装包不完整");
                        ok = true;
                        break;
                    } catch (final Throwable t) {
                        lastErr = t.getMessage() == null ? "网络异常" : t.getMessage();
                        try { if (out.exists()) out.delete(); } catch (Throwable ignored) {
                        }
                        // 用户主动取消不再切备用链路
                        if ("已取消".equals(lastErr)) break;
                    } finally {
                        try { if (fos != null) fos.close(); } catch (Throwable ignored) {
                        }
                        try { if (in != null) in.close(); } catch (Throwable ignored) {
                        }
                        try { if (resp != null) resp.close(); } catch (Throwable ignored) {
                        }
                    }
                }
                if (ok) {
                    UI.post(new Runnable() {
                        @Override
                        public void run() {
                            dismiss(pg[0]);
                            install(app, out);
                        }
                    });
                } else {
                    final String fErr = lastErr;
                    UI.post(new Runnable() {
                        @Override
                        public void run() {
                            dismiss(pg[0]);
                            Toast.makeText(app, TextUtils.isEmpty(fErr) ? "下载失败" : ("下载失败：" + fErr), Toast.LENGTH_LONG).show();
                        }
                    });
                }
            }
        }, "tk-update-dl");
        dlThread.start();
    }

    private static void install(Context app, File apk) {
        try {
            Intent i = new Intent(Intent.ACTION_VIEW);
            Uri uri;
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
                uri = FileProvider.getUriForFile(app, app.getPackageName() + ".fileprovider", apk);
                i.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION);
            } else {
                uri = Uri.fromFile(apk);
            }
            i.setDataAndType(uri, "application/vnd.android.package-archive");
            i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            app.startActivity(i);
        } catch (Throwable t) {
            Toast.makeText(app, "调起安装失败：" + (t.getMessage() == null ? "" : t.getMessage()), Toast.LENGTH_LONG).show();
        }
    }

    private static void dismiss(AlertDialog d) {
        try { if (d != null && d.isShowing()) d.dismiss(); } catch (Throwable ignored) {}
    }
}
'''

TK_DL_JAVA = r"""package com.github.tvbox.osc.util;

import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.content.Context;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.widget.Toast;

import androidx.core.app.NotificationCompat;

import java.io.BufferedOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.net.URI;
import java.util.ArrayList;
import java.util.List;
import java.util.concurrent.TimeUnit;

import javax.crypto.Cipher;
import javax.crypto.spec.IvParameterSpec;
import javax.crypto.spec.SecretKeySpec;

import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.ResponseBody;

import com.orhanobut.hawk.Hawk;

/**
 * 极简下载：m3u8 把分片按顺序拼成单个 ts（fMP4 则拼成 mp4），mp4 直链交给系统下载器。
 * 全部在后台线程，任何异常只提示不崩；退出 App 即停止（没有前台服务）。
 */
public class TkDownloader {
    public static volatile String lastUrl = "";
    public static volatile String lastTitle = "";

    private static volatile Thread worker = null;
    private static final java.util.ArrayList<Job> QUEUE = new java.util.ArrayList<Job>();
    private static int okCount = 0;
    private static int failCount = 0;
    private static final String CHANNEL = "tk_download";
    private static final int NOTI_ID = 9527;

    // 下载位置档位：0=影片/Movies，1=下载/Download；子目录统一 tvbox。设置页切换后调 refreshBucket()。
    private static volatile int dirBucket = 0;

    /** 从配置重读下载档位（主线程调用；worker 只读静态字段，不在子线程碰 Hawk）。 */
    public static void refreshBucket() {
        try {
            int v = Hawk.get(HawkConfig.DOWNLOAD_DIR, 0);
            dirBucket = (v == 1) ? 1 : 0;
        } catch (Throwable e) {
            dirBucket = 0;
        }
    }

    /** 当前档位对应的公共目录名（Environment.DIRECTORY_*）。 */
    private static String bucketEnv() {
        return dirBucket == 1 ? Environment.DIRECTORY_DOWNLOADS : Environment.DIRECTORY_MOVIES;
    }

    /** 提示/通知里展示的相对路径。 */
    private static String relPath() {
        return dirBucket == 1 ? "Download/tvbox" : "Movies/tvbox";
    }

    private static final OkHttpClient CLIENT = new OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(30, TimeUnit.SECONDS)
            .followRedirects(true)
            .build();

    public static final int ST_QUEUE = 0;
    public static final int ST_RUN = 1;
    public static final int ST_OK = 2;
    public static final int ST_FAIL = 3;

    static class Job {
        Context app;
        String url;
        String name;
        volatile int status = ST_QUEUE;
        volatile int done = 0;
        volatile int total = 0;
        volatile String msg = "";
    }

    /** 界面上的任务表：详情页「下载」按钮的文字、下载列表都读这里。 */
    public static final java.util.ArrayList<Job> TASKS = new java.util.ArrayList<Job>();
    private static volatile Job CUR = null;

    public static void start(final Context ctx, String urlIn, String title) {
        enqueue(ctx, urlIn, title);
    }

    public static int pending() {
        synchronized (QUEUE) {
            return QUEUE.size();
        }
    }

    /**
     * 把一个下载任务放进队列。多个任务串行执行，不会抢带宽，也不会互相覆盖文件。
     */
    public static void enqueue(final Context ctx, String urlIn, String title) {
        try {
            if (ctx == null) return;
            final Context app = ctx.getApplicationContext();
            refreshBucket();
            String url = urlIn == null ? "" : urlIn.trim();
            if (url.isEmpty()) url = lastUrl;
            if (url.isEmpty()) {
                tip(ctx, "这一集还没拿到地址，先播放一次再下");
                return;
            }
            if (url.contains("127.0.0.1") || url.contains("localhost")) {
                tip(ctx, "当前是本地代理地址，先正常播放再点下载");
                return;
            }
            if (Build.VERSION.SDK_INT >= 23
                    && ctx.checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                    != PackageManager.PERMISSION_GRANTED) {
                if (ctx instanceof Activity) {
                    ((Activity) ctx).requestPermissions(
                            new String[]{android.Manifest.permission.WRITE_EXTERNAL_STORAGE}, 9527);
                    tip(ctx, "先允许存储权限，再点一次下载");
                } else {
                    tip(ctx, "没有存储权限：请在系统设置里给本应用开存储权限，再点一次下载");
                }
                return;
            }
            if (outDir() == null) {
                tip(ctx, "创建下载目录失败");
                return;
            }
            String t = title;
            if (t == null || t.trim().isEmpty()) t = lastTitle;
            Job job = new Job();
            job.app = app;
            job.url = url;
            job.name = safeName(t);
            int left;
            synchronized (QUEUE) {
                QUEUE.add(job);
                left = QUEUE.size() - 1;
            }
            synchronized (TASKS) {
                TASKS.add(job);
                while (TASKS.size() > 40) {
                    Job old = TASKS.get(0);
                    if (old.status == ST_RUN || old.status == ST_QUEUE) break;
                    TASKS.remove(0);
                }
            }
            startWorker();
            tip(ctx, "已加入下载队列：" + job.name + (left > 0 ? ("（前面还有 " + left + " 个）") : ""));
        } catch (Throwable e) {
            e.printStackTrace();
        }
    }

    // 下载期间保持 CPU 醒着：一息屏，几十 MB 的分片流就断在半路
    private static android.os.PowerManager.WakeLock WL = null;

    private static void wlOn(Context ctx) {
        try {
            if (WL != null && WL.isHeld()) return;
            android.os.PowerManager pm = (android.os.PowerManager) ctx.getSystemService(Context.POWER_SERVICE);
            if (pm == null) return;
            WL = pm.newWakeLock(android.os.PowerManager.PARTIAL_WAKE_LOCK, "tkbox:download");
            WL.setReferenceCounted(false);
            WL.acquire(60 * 60 * 1000L);
        } catch (Throwable e) {
            e.printStackTrace();
        }
    }

    private static void wlOff() {
        try {
            if (WL != null && WL.isHeld()) WL.release();
        } catch (Throwable ignored) {
        }
        WL = null;
    }

    private static void startWorker() {
        synchronized (QUEUE) {
            if (worker != null && worker.isAlive()) return;
            worker = new Thread(new Runnable() {
                @Override
                public void run() {
                    loopWorker();
                }
            }, "tk-download");
            okCount = 0;
            failCount = 0;
            worker.start();
        }
    }

    private static void loopWorker() {
        Context lastApp = null;
        while (true) {
            Job job;
            synchronized (QUEUE) {
                if (QUEUE.isEmpty()) {
                    worker = null;
                    break;
                }
                job = QUEUE.remove(0);
            }
            lastApp = job.app;
            CUR = job;
            job.status = ST_RUN;
            wlOn(job.app);
            try {
                File dir = outDir();
                if (dir == null) throw new Exception("创建下载目录失败");
                if (job.url.toLowerCase().contains(".m3u8")) downloadM3u8(job.app, job.url, dir, job.name);
                else downloadMp4(job.app, job.url, dir, job.name);
                okCount++;
            } catch (Throwable e) {
                e.printStackTrace();
                failCount++;
                String msg = e.getMessage();
                done(job.app, job.name, false, msg == null ? "下载失败" : ("下载失败：" + msg));
            } finally {
                wlOff();
            }
        }
        if (lastApp != null && okCount + failCount > 1) {
            tip(lastApp, "这批下完了：成功 " + okCount + " 个，失败 " + failCount + " 个");
        }
    }

    private static File outDir() {
        try {
            File base = Environment.getExternalStoragePublicDirectory(bucketEnv());
            File d = new File(base, "tvbox");
            if (!d.exists() && !d.mkdirs() && !d.exists()) return null;
            return d;
        } catch (Throwable e) {
            e.printStackTrace();
            return null;
        }
    }

    private static String safeName(String raw) {
        String s = raw == null ? "" : raw.trim();
        if (s.isEmpty()) s = "video";
        s = s.replace("\\", " ").replace("/", " ").replace(":", " ")
                .replace("*", " ").replace("?", " ").replace("\"", " ")
                .replace("<", " ").replace(">", " ").replace("|", " ");
        s = s.replaceAll("\\s+", " ").trim();
        if (s.length() > 80) s = s.substring(0, 80).trim();
        if (s.isEmpty()) s = "video";
        return s;
    }

    // ---------------------------------------------------------------- mp4
    private static void downloadMp4(Context ctx, String url, File dir, String name) throws Exception {
        DownloadManager dm = (DownloadManager) ctx.getSystemService(Context.DOWNLOAD_SERVICE);
        if (dm == null) throw new RuntimeException("系统下载服务不可用");
        DownloadManager.Request req = new DownloadManager.Request(Uri.parse(url));
        req.setDestinationInExternalPublicDir(bucketEnv(), "tvbox/" + name + ".mp4");
        req.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
        req.setTitle(name);
        req.allowScanningByMediaScanner();
        try {
            req.addRequestHeader("User-Agent", "okhttp/3.12.11");
        } catch (Throwable ignored) {
        }
        dm.enqueue(req);
        done(ctx, name, true, relPath() + "/" + name + ".mp4");
    }

    // ---------------------------------------------------------------- m3u8
    private static void downloadM3u8(Context ctx, String url, File dir, String name) throws Exception {
        String cur = url;
        String text = getText(cur);
        for (int i = 0; i < 3; i++) {
            if (text == null) throw new RuntimeException("清单读取失败");
            String variant = pickVariant(cur, text);
            if (variant == null) break;
            cur = variant;
            text = getText(cur);
        }
        if (text == null || !text.contains("#EXTINF")) throw new RuntimeException("这不是媒体清单（可能是网页地址）");

        List<String> segs = new ArrayList<>();
        String keyUri = null;
        String ivHex = null;
        boolean hasMap = false;
        String[] lines = text.split("\\r?\\n");
        boolean nextIsSeg = false;
        for (int i = 0; i < lines.length; i++) {
            String line = lines[i].trim();
            if (line.isEmpty()) continue;
            if (line.startsWith("#EXT-X-MAP")) {
                String m = attr(line, "URI");
                if (m != null) {
                    segs.add(resolve(cur, m));
                    hasMap = true;
                }
                continue;
            }
            if (line.startsWith("#EXT-X-KEY")) {
                String method = attr(line, "METHOD");
                if (method != null && method.equalsIgnoreCase("AES-128")) {
                    keyUri = attr(line, "URI");
                    ivHex = attr(line, "IV");
                }
                continue;
            }
            if (line.startsWith("#EXTINF")) {
                nextIsSeg = true;
                continue;
            }
            if (line.startsWith("#")) continue;
            if (nextIsSeg) {
                segs.add(resolve(cur, line));
                nextIsSeg = false;
            }
        }
        if (segs.isEmpty()) throw new RuntimeException("清单里没有分片");

        byte[] key = null;
        if (keyUri != null) key = getBytes(resolve(cur, keyUri));

        File out = new File(dir, name + (hasMap ? ".mp4" : ".ts"));
        if (out.exists()) out.delete();
        FileOutputStream fos = new FileOutputStream(out, true);
        BufferedOutputStream bos = new BufferedOutputStream(fos, 16 * 1024);
        int total = segs.size();
        int doneCount = 0;
        long seq = 0;
        try {
            for (String s : segs) {
                byte[] data = getBytesRetry(s, 3);
                if (key != null && data != null) data = decrypt(data, key, iv(ivHex, seq));
                if (data != null && data.length > 0) bos.write(data);
                doneCount++;
                seq++;
                if (doneCount % 5 == 0 || doneCount == total) progress(ctx, name, doneCount, total);
            }
        } finally {
            try {
                bos.flush();
                bos.close();
            } catch (Throwable ignored) {
            }
        }
        if (out.length() <= 0) throw new RuntimeException("没有下到任何数据（源可能需要特定请求头或已过期）");
        scan(ctx, out);
        done(ctx, name, true, out.getAbsolutePath());
    }

    private static String pickVariant(String base, String text) {
        try {
            String[] lines = text.split("\\r?\\n");
            long bestBand = -1;
            String best = null;
            long band = 0;
            for (String raw : lines) {
                String line = raw.trim();
                if (line.startsWith("#EXT-X-STREAM-INF")) {
                    String b = attr(line, "BANDWIDTH");
                    band = b == null ? 0 : parseLong(b);
                    continue;
                }
                if (line.isEmpty() || line.startsWith("#")) continue;
                if (band >= bestBand) {
                    bestBand = band;
                    best = resolve(base, line);
                }
                band = 0;
            }
            return best;
        } catch (Throwable e) {
            return null;
        }
    }

    private static String resolve(String base, String rel) {
        String r = rel == null ? "" : rel.trim();
        if (r.startsWith("http://") || r.startsWith("https://")) return r;
        try {
            URI b = URI.create(base);
            URI u = b.resolve(r);
            if (u != null) return u.toString();
        } catch (Throwable ignored) {
        }
        try {
            int q = base.indexOf('?');
            String clean = q > 0 ? base.substring(0, q) : base;
            int sl = clean.lastIndexOf('/');
            if (sl > 0) return clean.substring(0, sl + 1) + r;
        } catch (Throwable ignored) {
        }
        return r;
    }

    private static String getText(String url) throws Exception {
        byte[] b = getBytes(url);
        if (b == null) return null;
        return new String(b, "UTF-8");
    }

    private static final String TK_UA = "Mozilla/5.0 (Linux; Android 9; TV) AppleWebKit/537.36 "
            + "(KHTML, like Gecko) Chrome/90.0.4430.91 Mobile Safari/537.36";

    private static String refererOf(String url) {
        try {
            int i = url.indexOf("://");
            if (i < 0) return null;
            int j = url.indexOf('/', i + 3);
            if (j < 0) return null;
            return url.substring(0, j + 1);
        } catch (Throwable t) {
            return null;
        }
    }

    private static byte[] getBytes(String url) throws Exception {
        Request.Builder rb = new Request.Builder().url(url).get();
        rb.header("User-Agent", TK_UA);
        String tkRef = refererOf(url);
        if (tkRef != null) rb.header("Referer", tkRef);
        Request req = rb.build();
        Response resp = CLIENT.newCall(req).execute();
        try {
            ResponseBody body = resp.body();
            if (!resp.isSuccessful() || body == null) throw new RuntimeException("HTTP " + resp.code());
            return body.bytes();
        } finally {
            try {
                resp.close();
            } catch (Throwable ignored) {
            }
        }
    }

    private static byte[] getBytesRetry(String url, int tries) {
        Throwable last = null;
        for (int i = 0; i < tries; i++) {
            try {
                byte[] b = getBytes(url);
                if (b != null && b.length > 0) return b;
                last = new RuntimeException("空响应");
            } catch (Throwable e) {
                last = e;
            }
            try {
                Thread.sleep(400L * (i + 1));
            } catch (InterruptedException ie) {
                Thread.currentThread().interrupt();
                return null;
            }
        }
        if (last != null) last.printStackTrace();
        return null;
    }

    private static String attr(String line, String name) {
        try {
            String tag = name + "=";
            int i = line.indexOf(tag);
            if (i < 0) return null;
            int start = i + tag.length();
            if (start >= line.length()) return null;
            char c = line.charAt(start);
            if (c == '"') {
                int end = line.indexOf('"', start + 1);
                if (end > start) return line.substring(start + 1, end);
                return null;
            }
            int end = start;
            while (end < line.length()) {
                char ch = line.charAt(end);
                if (ch == ',' || ch == '"') break;
                end++;
            }
            return line.substring(start, end).trim();
        } catch (Throwable e) {
            return null;
        }
    }

    private static long parseLong(String s) {
        try {
            return Long.parseLong(s.trim());
        } catch (Throwable e) {
            return 0;
        }
    }

    private static byte[] iv(String ivHex, long seq) {
        byte[] out = new byte[16];
        if (ivHex != null && ivHex.length() >= 32) {
            try {
                String h = ivHex.startsWith("0x") || ivHex.startsWith("0X") ? ivHex.substring(2) : ivHex;
                if (h.length() >= 32) {
                    for (int i = 0; i < 16; i++) {
                        out[i] = (byte) Integer.parseInt(h.substring(i * 2, i * 2 + 2), 16);
                    }
                    return out;
                }
            } catch (Throwable ignored) {
            }
        }
        for (int i = 0; i < 8; i++) {
            out[15 - i] = (byte) ((seq >>> (8 * i)) & 0xFF);
        }
        return out;
    }

    private static byte[] decrypt(byte[] data, byte[] key, byte[] iv) throws Exception {
        Cipher c = Cipher.getInstance("AES/CBC/PKCS5Padding");
        c.init(Cipher.DECRYPT_MODE, new SecretKeySpec(key, "AES"), new IvParameterSpec(iv));
        return c.doFinal(data);
    }

    private static void scan(Context ctx, File f) {
        try {
            android.media.MediaScannerConnection.scanFile(ctx, new String[]{f.getAbsolutePath()}, null, null);
        } catch (Throwable ignored) {
        }
    }

    // ---------------------------------------------------------------- 提示
    private static void tip(final Context ctx, final String msg) {
        try {
            new Handler(Looper.getMainLooper()).post(new Runnable() {
                @Override
                public void run() {
                    try {
                        Toast.makeText(ctx, msg, Toast.LENGTH_SHORT).show();
                    } catch (Throwable ignored) {
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }

    private static void progress(Context ctx, String name, int done, int total) {
        try {
            Job j = CUR;
            if (j != null) {
                j.total = total;
                j.done = done;
            }
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm == null) return;
            if (Build.VERSION.SDK_INT >= 26) {
                nm.createNotificationChannel(new NotificationChannel(CHANNEL, "下载", NotificationManager.IMPORTANCE_LOW));
            }
            NotificationCompat.Builder b = new NotificationCompat.Builder(ctx, CHANNEL)
                    .setSmallIcon(android.R.drawable.stat_sys_download)
                    .setContentTitle("正在下载 " + name)
                    .setContentText(done + " / " + total + " 段")
                    .setProgress(total, done, false)
                    .setOngoing(true)
                    .setOnlyAlertOnce(true);
            nm.notify(NOTI_ID, b.build());
        } catch (Throwable ignored) {
        }
    }

    private static void done(Context ctx, String name, boolean ok, String extra) {
        try {
            Job j = CUR;
            if (j != null) {
                j.status = ok ? ST_OK : ST_FAIL;
                j.msg = extra == null ? "" : extra;
                if (ok) {
                    j.done = j.total;
                }
            }
            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);
            if (nm != null) {
                if (Build.VERSION.SDK_INT >= 26) {
                    nm.createNotificationChannel(new NotificationChannel(CHANNEL, "下载", NotificationManager.IMPORTANCE_LOW));
                }
                NotificationCompat.Builder b = new NotificationCompat.Builder(ctx, CHANNEL)
                        .setSmallIcon(ok ? android.R.drawable.stat_sys_download_done : android.R.drawable.stat_notify_error)
                        .setContentTitle((ok ? "下载完成 " : "下载失败 ") + name)
                        .setContentText(extra == null ? relPath() : extra)
                        .setAutoCancel(true);
                nm.notify(NOTI_ID, b.build());
            }
            tip(ctx, (ok ? "下载完成：" : "下载失败：") + name + (extra == null ? "" : ("\n" + extra)));
        } catch (Throwable ignored) {
        }
    }

    /** 详情页「下载」按钮上的文字：没任务→「下载」；有任务→「下载 3/10」，有失败带个标记。 */
    public static String label() {
        synchronized (TASKS) {
            if (TASKS.isEmpty()) return "下载";
            int total = TASKS.size();
            int okc = 0;
            int fail = 0;
            for (Job t : TASKS) {
                if (t.status == ST_OK) okc++;
                else if (t.status == ST_FAIL) fail++;
            }
            String s = "↓" + okc + "/" + total;
            if (fail > 0) s = s + "·" + fail;
            return s;
        }
    }

    /** 下载列表正文：每集一行，排队/下载中百分比/完成/失败原因。 */
    public static String listText() {
        StringBuilder sb = new StringBuilder();
        synchronized (TASKS) {
            if (TASKS.isEmpty()) return "还没有下载任务";
            for (int i = TASKS.size() - 1; i >= 0; i--) {
                Job t = TASKS.get(i);
                sb.append(t.name).append("    ");
                if (t.status == ST_QUEUE) {
                    sb.append("排队中");
                } else if (t.status == ST_RUN) {
                    if (t.total > 0) sb.append("下载中 ").append(t.done * 100 / t.total).append("%");
                    else sb.append("下载中");
                } else if (t.status == ST_OK) {
                    sb.append("完成");
                } else {
                    sb.append("失败");
                    if (t.msg != null && !t.msg.isEmpty()) sb.append("：").append(t.msg);
                }
                sb.append("\n\n");
            }
        }
        return sb.toString();
    }

    public static void showList(Context ctx) {
        try {
            new AlertDialog.Builder(ctx)
                    .setTitle("下载列表")
                    .setMessage(listText())
                    .setPositiveButton("知道了", null)
                    .show();
        } catch (Throwable ignored) {
        }
    }
}
"""


def log(msg):
    print('  + ' + msg)


def jp(*parts):
    return os.path.join(SRC, *parts)


def read_text(path):
    with open(path, encoding='utf-8') as f:
        return _TkText(f.read())


REPLACE_MISS = []      # 每一处「拿锚点去 replace」没命中的记录
REPLACE_SUSPECT = []   # 其中属于「整段 Java 结构锚点」的（这种没命中=补丁根本没生效）


class _TkText(str):
    """read_text 的返回值。

    为什么要有这个类：以前 replace 没命中时脚本照常往下跑、照常出包，
    版本号错标了六个版本都没人发现。这里让每个 replace 自己报账 ——
    结构锚点（带缩进的多行 Java 片段）没命中 = 这处补丁没生效，必须看得见。
    """
    def replace(self, old, new, count=-1):
        try:
            if old and self.count(old) == 0:
                one = old.replace(chr(10), ' / ')[:70]
                if len(old) >= 60 and ('    ' in old or chr(10) in old):
                    REPLACE_SUSPECT.append(one)
                else:
                    REPLACE_MISS.append(one)
        except Exception:
            pass
        return _TkText(super().replace(old, new, count))


def fail(msg, where=''):
    """统一失败出口：一句话 + 上下文。原来只有一句话，云端日志里还得回头翻 4800 行找位置。"""
    print('  !! 中止：%s%s' % (msg, ('  ← ' + where) if where else ''))
    raise SystemExit(2)


_BACKED = set()      # 本次运行内已备份过的文件，避免重复覆盖原始备份


def write_text(path, text):
    # 首次覆盖已有文件前，把原件备份到源码树外（.tk-backup），出问题可回滚；全新生成的文件不备份。
    try:
        if os.path.isfile(path) and path not in _BACKED:
            rel = os.path.relpath(path, SRC)
            bdir = os.path.join(os.path.dirname(SRC), '.tk-backup')
            bpath = os.path.join(bdir, rel)
            os.makedirs(os.path.dirname(bpath), exist_ok=True)
            shutil.copy2(path, bpath)
            _BACKED.add(path)
    except Exception:
        pass
    with open(path, 'w', encoding='utf-8') as f:
        f.write(text)


# ---------------------------------------------------------------- 图标
ICONS['v_download'] = ('<vector xmlns:android="http://schemas.android.com/apk/res/android"'
    ' android:width="26dp" android:height="26dp"'
    ' android:viewportWidth="24" android:viewportHeight="24" android:tint="#FFFFFF">'
    '<group android:pivotX="12.0" android:pivotY="12.0" android:scaleX="0.9545" android:scaleY="0.9545">'
    '<path android:fillColor="@android:color/white" android:pathData="M9.5,2h5v10h-5z"/>'
    '<path android:fillColor="@android:color/white" android:pathData="M5.5,11h13l-6.5,9.5z"/>'
    '<path android:fillColor="@android:color/white" android:pathData="M3,20.5h18v2.5h-18z"/>'
    '</group></vector>')

# NZ 品牌图标：圆角实心播放三角 + 镂空 NZ（evenOdd 负空间）。
# 只用两种元素——播放三角（视频）与 NZ 两个字母，缩到 48px 仍能认出。
# ---------------------------------------------------------------- 桌面启动图标（NZ）
# 图形用 M2：右指圆角三角被两道平行斜缝切成三块，读作「速度条 / 播放」，单色白。
# 落地方式：Android 8+ 走 adaptive icon（渐变满幅、不受系统白底方框裁切），
# 老设备走各密度 PNG（同时覆盖上游原有的 drawable-*/app_icon.png）。
ICON_M2_PATH = ('M14.82 8.74 L16.32 14.44 L17.91 13.58 L18.6 13.18 L19.02 12.89 L19.31 12.62 L19.45 12.43 L19.52 12.29 L19.57 12.1 L19.57 11.9 L19.52 11.71 L19.45 11.57 L19.31 11.38 L19.14 11.21 L18.83 10.97 L18.23 10.6 Z M10.39 6.33 L13.01 16.25 L15.56 14.86 L13.89 8.47 L13.8 8.18 Z M6.01 4.25 L5.79 4.28 L5.61 4.35 L5.44 4.47 L5.31 4.62 L5.2 4.82 L5.13 5.01 L5.06 5.33 L5.02 5.69 L5.0 6.12 L5.0 17.88 L5.02 18.31 L5.07 18.73 L5.13 18.99 L5.26 19.3 L5.39 19.48 L5.61 19.65 L5.79 19.72 L6.08 19.75 L6.33 19.72 L6.65 19.63 L7.06 19.46 L7.58 19.2 L12.22 16.68 L12.24 16.64 L9.38 5.78 L7.75 4.89 L6.95 4.49 L6.42 4.3 L6.21 4.26 Z')

ICON_B64 = {
    'mdpi': ('iVBORw0KGgoAAAANSUhEUgAAADAAAAAwCAIAAADYYG7QAAADtUlEQVR42s3YTWicRRzH8e88SVNJjWJblebQxmDqppisydqDB19ysCIeRNFLQRHBkydBRUVLLdWDL0cLVQvSi1RQiyJ4sNGC5tCa7CraGIOIUVQQ02325Xl2n+eZ8fBk3WefndmMdnWfYQ+7wzzPfnaemfn/WKFeG0YKVOMVf2/V6aDQj5QOChC6+5uucpxUaVDCSZUmBkqHBoWTKg1SOKnStK6hFGh0oJ5q2kC91thv+/9Jg3KcVGkaM5QaDVL0W2noY/J2/IDFOXz/v9Og6Leam6m7uP8gQOlPZo/z+UmU332NBK/mWD2pnVmiNrSNux/jqbfJznRTE4Lrcf4CZdexWjebtxBv24bZ/xzOAJdfdbEaCRWP80XKLqFCin6rX4kg0QYuYeR6RicYm+a9o6z88I81IXgeVY+Q+FWO1Zxr2+4ciwtkcjx9lEcOsH3YVhMoym70gBKaxLY373Ct6bocP31PtYQQ5G7l4DEmb9pAEyrKVYpruLUmJf5dspkYO5432jYyzqZBlr5a/7hpgL0zDAyy7176Nic1gaRcYbWIW0eij6mymRg3PP10zeljbJLv8s2ePTdQq3HzHbz8JrfdSZRtgpByheIF3HrsvNFrIpDFWWwyZXKci4Euu4IdI3xbYOt2Hn6U519ldDfFNbw6UthoIpBFZcCwrjPT/PYLq3+0TNI3jYd4zbUcfoVnDzE4ZKlBmqp9sjIYZmh4F0NbOVeIESc4M0cQNHtumeHJZyw1hpDfXqdMTQgyUy2g8QlKFZYWkyPtNLpqr62aHUx7psifRTXmcMuljI2Tn28OOH2aF1+y1LSFfFMN79AyWX5eYeXHZk/2RhbmAZaXefwJDhyiVLHUoFpKhzlRYDZdeTU7dlKYZ9foes9UjhPv8MJhTn1qOv1Mmnhi3CjfdGjZveTPrr8vrTH3BX7IJ7P/QvP3GroITfSMCgVqHh99wEMP8O779nsqoYkS40aaUBGEnUCT07ge+++jWLI/b7SaaA2ZNaHE9ajVCM2g/Je8cQRJVzQo0a/XhJJqhVq9055fXuLYERYWGld1QYNKhPyoFnoeXr2ls1ptofz+K2+9zmenkHRX05oY6wGeR93X3Hfxa/bdA1Bc5cRxPjyJH8QGdE3TOIf8ANel7qMMf6jNfoznE0rOzOH5rQO6qUE5Qj04gR82IrfQ52KpLcDd1yCFkypNLDGmQ9NIjKnRoES6NKbE2DONNjH2UtOeGHusSSTG3mtiAS0dGt051FNN2znUaw1S/AW/D1vXNvrl4QAAAABJRU5ErkJggg=='),
    'hdpi': ('iVBORw0KGgoAAAANSUhEUgAAAEgAAABICAIAAADajyQQAAAF00lEQVR42t3aW2wUVRjA8f8ZFsutFmpppA3GSimlRWhLmxhvCQ9EozHWRH0QJRpiNYqJPvgmCZoYY/DFBy5ye6BKjNFIVDTGB+2DIRDKttRtwWIBkTRKyu7S3Z2ZvczxYbvDXmZ3Z2d7gTkPzXamc/b8OnO+8803I+TuOiRIAQIppj6bP5MbMbckfzU/c/PYrL8xjzX/jNyNVh2an3M7NAcJabus+kQorlQBiitVSKG4UoUUiitVSBRXqpIwF6qSl6ILVclw70JVao65TpUW7t2lSoV716nMM+Y2VTKlcqHKzDzcpjLDvdtUZvBwmwqJ4kpV+hxzpKqsZWHVLahC4nGuemYHXd1Ig7/66TvKyIlbR4UUHoeq2lV0dQMIhcYuGrv428cPu7kwMPeqWIKwqjicV/WtZLV7WnljD9t2cXfDnKmiMQKTBG4QiysOo8Xiaixb60O828uqjtlWRWMEbhAMEYunwr2zGDhvPvmaotD6IBLqGlmwZMZVmo4/SDBELJHeoeIwsie/Pl9r6kQKKmvY+SWbX8BTMf0qCarOdT+TYeJGboeK0/WqkIv6VSxeyoUhKhbS3cPOXh5+CiGmR2WAquEPEgqTkPk6VJyvwgWaUFjdga5xcRigupYt77DjAOseKEslJRENf4CwSsLIP3KRuUCXpipma+pACkb6b26pa+CtD3n7Izx3lKwyJKrK9SARFYOCV5nIrCuWnDEVcdG8EQTnvDlhs5PV65GC+XfYUiUk4cjUWZIyezD5B6k4zAOLtuX1VK/g0nnUcPaute1I6N7KltdZtCSvKkkKBFE1DDJX4SKq9BJ36dlt0bamnUSCPwezt7e0IQXnfWx+mk8O8eRzeCoyVPEEoTD+AKqOIXNyi+KqnCS4pJy9aGtuRwpGBnJylEYWVTIyRCLO4kqef5ldn7HpcVCIJwiFCATRotkLYCmq9Nr9dKuA5g5QGD5jsYI3r0dTGRud2nJXDdve5P1dNDSmSGWpzHXM0f1V0XbnMuruZfwKgQnrq9GXeZU2NvHxp7z3AUury1SlStzO7hrttLUdGDCSO802IAWD/RaHPLqJvQdZUV+OKi2lKvle2DZMCnw5Qb9uJfM8nD6FplocVVPDqz3lqFKPah3c4WNvmjXdj+JheMBi17p2YnF8Z60PLE+VrHk4q1vYO2MLFtKwhokJxq9k79rQCYIzpy2OunaN/QfKUWWF+1LqFvZbSxu6hvdk9va2TiR4c6ZZXx89r3F1vBxVsjTguMaE3asxHMZ7mieezUxNaqlbyYUxgkGqqgBGR9m7jzPeMs+VWcyZSRWwppWKRQz2YxgoSvZJu/Idg16aW/i8l+M/Fc3Zbaryl7iLVmOwbfPMp6WNUIjRc9m72jci4eBBXnqR749PoyoN5qByZr9t6EQKBjKnUzTK2BhS8M9VovEyY6BluHda5bTf2rqQAm8qAEqDvt94ZStHjpS5CudTIfHMuAq4bzVVy/ANoev4hti/j9HRMjOmwiozKpZeu00YJcCEYH0Hfb+yvYeLl8rPA4uq0sK9fVUsjqqh6yXA/h3H70eKWVOlStw2VdEYkQjxRAmX4uQNvvqCb79Gj5V/J2JflTnHCqhi0RQpNYii4T4e4/gxjhxiMjwt91clqcCcY/lUUR01kqpIpg0iFstLMgx++ZHew1z7z/rfNPOq1ByzUDFFyrdoBvzWqpO/c3gvly/lPfmzokIKj0VRUtPRVRKy0CBGh7NJ530c2sPZgUKX9GypsnJFUCNomq3y3eWL/HyMx7qRBn8M8M1RTp1IFcnmXoUUQm5/BEOi6WgqhrQ7iGS/y5ajR5mcLB5+ZleFFB4iYfQSy3dmvxMThb5s7lRI4UHTShuEzS+bU1XaK0fuUqW//eYqVe7r6S5RZb2e7h5V0Ue1t6uq8KPa21hV4FHt7a3KeT3dLarM19NdpMp9VOsSlVXt3hWqnHXMLarMdcxFqvQSt6tUZonbbarc1/pcokLyP/jjeyUTOlFbAAAAAElFTkSuQmCC'),
    'xhdpi': ('iVBORw0KGgoAAAANSUhEUgAAAGAAAABgCAIAAABt+uBvAAAIOElEQVR42u3ce2wcRx3A8e+szwY7dts4aVNScEmd2E5a4kdMBBJBtEghlRBCbUVBVcsrqKitqKiEUKpIpFWJADVIFYKobvpQRVJEC0K0jYgAQYoqQRO/IKntxG0DbUwbEvse9u3j7nb4487nO9/u3u3dnn2uZv6IotvRzOwnszvzm5mskD9fDyAFEsj5Uwog5y/zl9J/d8iZ+0tOUeRmKMyZLYq8/JkMTrXkFQUUZnBrlZgvn/yiPOoSmtLx0AE0peOhgxSa0vHQATSl46GT34OUToEOMtuDlI6TTvolrXRcdZDpUUzpuOggM/MgpeOsA0JTOh46uY+Y0nHQyT5iSsdZJz/UUDrSoRZN6XjozIcaSsdFJ+cdpHQcW5V5BykdF530gpnScdVxjOaVzoJOYTSvdPJ0XEINpZNTlKZ0PHQKQg2lU1CUpnQ8dJCEgtTR6tl5D107sHTGX+XkUS5NrWgdJELu7wys79x8P5++i2yybYaP8cenuPj2CtXBlkL+sDMYHa2OvX+msYVFyU7x2ov84Umil1aSTspGNzEsLbD3Tmubgw6g1fGJL/Lgr9n1LT7QtAJ0kilic8xE0E2k1AJ7K7dciUdqaGTn19n7PD031a5OMpmhMS239aAKxqyGJoqm5tXs+mYt6lhJYjHCUQwzcylv4zCQET09pSqa1n2Uy64CwfqNtPcsv46VIDpLNIqZWKglp1ItsPlO+lIpqWMbEiLT3P8Y9/2Ua9qXR8dKEI4QiWFZebXkC2hBzgZ9AAliM0y9Sdc29jzB7h/Q+qGl0zEtIlGiMRKpxbUUCGgBz5VLSZ39mfzjg5k1qb7P8NCzfOleGpurq2NYzISJzZJIOtTiIJAJNZZQB7hiLVe1IWFiaOHHUIibbuGRX/K5r1DfELCOlJgW02Fis6Rsp8HBWSc9igUVZ/kgorMfBGf+STKZ9/uqFm7ZzcNP0/3JgHRANwhHiM2Rsl2GTlcdx2i+3CgUP52osw8JhsG5MYera9Zxx3cq1pHoBtNh4nFS0n3h1EunMJqvLEb38Z7uQdSBYGzQOcPqtVzdBoI167hmgz8dW2LoTEeYiyOly82XpFO4Jl35CkZpqamFj3QAjA+75tncg4RYjH0/454HufLq4jpSEtcJh5nTsW3XZpesk3NGcSl1Mvffh4Q3xzDiLhl6kQJD59xZtu/gRwPccTdNq5x1UpL4HDNhdB0br2b70ZnvQUGtfvlKnX0AKZuz/3IB6kbTkILXRzPD3M4v8OghPn8b9Q0LzU6mmJ0jPJOOLYs026dOdqIY0Nqgr7TxBkIfBBhzecqaVtG2EQSnR3KiuRZu/yqPPs6Nu0jZzM4SjmCaJU2d/OvkbhxWvnLqE6i+gfYtSMHrQ655ru8FODuBZeYPc2vZfS+PHKDrhlInlmXppHtQcOvKflNXHxLO/5vIjOtTJgXJBBOnHa5u6uQnj7FnH61rqqSTc0YxAB3/Rpt7QWDD2IjLbOB6QvVIwalR10Ju/CwDz9DTVw2d+Y3DoPYk/KZrO2hsQboDNTSwaQuWxWuvepVz+eXs/zEb2gPXyV8PqnzHxm/SNDq3guC0+2zoug5iMSbGiUY8VywbuPW2wHUKQ42K97PKeMokXPwf7513zrB1W3p3gdGh4qUFrbMo1Fhyncx0WQCcdnnLdGymsRkEwye9yjFNXvhN4Dq5ocZy6ADr21i9Bun+lNXV8bEeJAy596BIhO/vYfKtwHWyx1+C2ikutxMZOn9/BWk7Z+jpRwqm3uG9dx2u/vU4X/sGw6PV0EmPYsHto5eXNm0hHicS4Y0zzhm6t2VqGc4P/Scn+e4D7HuI6XCVdLITxYBOGZSXurdnihpxectsuI4rWgGG5x/DCxc4cIC7v83wSDXeO7k7EVpwOuX2oNa1fPhapHAFEoLuXqRg8CTRKE8McOedvPQyKbvaOrnRfOVnMCpI3R9HwqlRLMs5Q28/EmbCfPl2jjyHlajGiF6ok7/tU/kJlbJTz3YQmCZjp5xmNzZzc5kW60Y1ZoNuOiBCAZ/fKS9t7UNo2JKRQbr78i4NDfL4QSYnqxFnFdVx3Dhcch1gVTPtXSAYOrHw47m32LuH7z2wjDrIbA8K6nRT2am3n4lxJiaYjaHrHH6Woy/Pb9Qsmw4Qqgmd9GzwucNIm/0PMzKElazS+o4vHaQIBaBjCxImc7MVAW3qzLyGTvyjeqtffnWyj1i5OunNP1MnJbHLfQ9Jm78d59DBTAm1pJN+xMrSscHU0Q2kXVGoMXySgV/wxtmqriuXrTPfg3zp2DamiaEv/gf3m86MceggI8PVXnWvRAdJyIeOlBhxDCOz/bSo3Sm7VJqpd3hmgFf+gk2N64AIlaSTsjENTMPrlgy9OE14hiNPc/T3ecdzalgnfdLeUyeVRNexLKeQLb+aixe8aAyd3/6K54+g68WLqhmd3FCjoKxUCiOOabmE+wXV/Pc8s1GaL1tMk0px7EUOP8ml6VKLqhmdbA/Kz5pIYBpYpvuBLadqpM2x33HrXXnj9/E/ceQp3v6Pv6JqRic9iuVkTSQxdBKW53E292oODyBh+6fQdUZOcOwl3p0qs6ja0AEh5H07kIKkRTxOMulaTSmnKmVpLV45OkhCmCZmnKRd0S29T3WQIkQ8VuktvX913M8oKh2vM4pKx+UreErHeeNQ6RTZOFQ65WwcKh2vjUOl47VxqHTI/7iJ0il541DpUPTjJkrH6+MmSsf5fxwqHa9ma0rHu9ma0vFutqZ0vJrt8BU8pbN4oqh0pNcdaUrH645Y9LFbpVNQlKZ0PHTSoYbScdUB/g/Ievda6RqADgAAAABJRU5ErkJggg=='),
    'xxhdpi': ('iVBORw0KGgoAAAANSUhEUgAAAJAAAACQCAIAAABoJHXvAAANM0lEQVR42u2daWwc1R3Af7Ne53KCEockJHECCUmcOIftXNACAVoJ1KqohygCAQ39UFrUiOtDRaFVJa4WaFAVmjQXCCGatDQHUhOohGhBaQmEOHYu53JCAoQcEHvX9u7O7uzO9MPMHt5d786udy7z3ofIa8/Me/t++c28+b9L0lZPBAlAAyTj3z4fQZPQU+bH9JHJv6aOT10n+/ScK2d/lPpcJ/vErHxzMkqVkHwl1MyXUMq4VL7js04s9AUzqjTzmma/UVYJJZ+gNWBa2EYL8AtaXnFL/61P0PKKW/pHv6DlFbf0jz5Byytu6cf7BS2vuKUf6RO0vOJWspUoaHnELf0Hn6DlFbf0Y/yCllfcShkmaHnDLf2jX9Dyilv68T5ByytuJZ9hgpZH3EpG6wUtj7il/+AXtLzilv6DT9DyilupaL2g5Q23cqP1ghYup5XsDxO0vOBW0jBByyNu6b/1C1pecUv/wSfc8hCtZKRDuOURWvozTLjlGVp6tF645RlaqWi9cMsbtCBzXKJwy/W06DvyV7jldlrJcYnCLY/QyukPE265m1bf/jDhlutpZfSHCbe8QCvZHybc8gitvtF64ZbraWVE64VbXqCVanQ4QWtsHbVTiYb4ooNYWLhlcmal3wFaQ0Zyx5M03Ggco0Q5souWnRzdjaoJtwrPJ5K0Z+vtduvu55n3LXLTuQ7e2cjB99G0gbklDVZagKQ9U28rrYmzeHATBdK5Dv61nkO7hFvZtOJxQhGf3a2MOcsonCbO4KfPs2ItU+eJ55bxMRYn2E2gGyXus7tNOLkBM2laIw+uZ/mzjJti2q3BeCdUFAI9dPegxPNNmbWhBV87CZNJkmi8iXnXs2cnb79M96Wvl1tyjEiEuJqVkc/u962a0ZSUqvx84/s88TfmL/tauKVpyFE6A/T25tLKiNbb9nY8ZARlpKEjWPrdQe6WCnKEQIDeEKraXwn9dscyqvyUl2Y04/OTSOjegTp42oSaRiSKHEHtb65e+kSf7ZGnctPwkdTVG1eW4IEXmNHoeVoJlUiErgDhMKpWlFbWIBxb4oQDSfWLjCsnNOIKD69ixYtMmu5JWgmV3hCBAKEIqgaSyRL6HIjqlp1mLU5neqwFYPYiHt/I8se5bKxnaMUThMIEgsgyKrmxjMIl9HuGFjB9Pv5hKFGAo/uSVeHjmltovpH3tvH2JiJh99JKJAhHiMayMzJNK3edDrt6TMpL/mqmzzOuc/4MgS/TfxoylFvu4um/cuud+KtdRyueoLeXrkAOLUqilXeIgFtpZT3GNDjWmv3Xmsv44c948jVu+B6S5ApaMYWeXoJB5GiejEovoc9LtIDZi9MZHW3Jf0zteO55hF+vYXazk7SUOMFuunuIxUpZga1ICX0O9B0PJNXNZMRlxpWPtBQ68spZPPoCjz7HlBl204opBLsJdqPE+4k8lWu/Jvm8RAvw+ZjZZFw52Mn5M0WOn7OQ366hdpxNtBSFYJCedKy2gm71MwjHhnEZA70rLkpndLTVVBB5wbWW04rGCAbo7iaeKBjVLd8t43+sx2jp7Y5URkf2mTqlYWG6YGPHp5uRFaClEZXp0mO1iXJXvC6hY9ZnKy2tEsAm1DF6vFGM422oqgnGC9Jh7vGT+MPL3PQdUlGeMmmBLBMI0BtGVU2sJj9Qtwqsqu1iWsZdcaHxQzjEmWPFj68ZxZSrjXIeb2fUaO57kN/9iTmNZdHSiMh0BQiHSGjZVWeZWxn9Yd6ilQKmX9PsXbEp+Q6rcPwwwLSZPPZ7fvUMU6abpaVCJEJnkHAYTc2pCmvdyruqthdo6W2/1K3sSKs5YM3pEra3pX8/t4mnVrHiMS6fUIiWqhIKE+giHEFT81WF5W4lQ1MOjNUdcLqsliumGlmcPERUNhE4noe/2ihS+/7sZuTS63luDXcsZ0RN9hdMqIRDObFaB9zK6A/zFq3UXVHPQknQcbj48UOGMn22UYwzJwn15Dngttt5cQO33Y6/GvQekF4CXUSiaFqBSrTHrXxTZrF+HHyFH2NSKXfFRqMAqsqRg/mPGTmKO5ezci3X3Uywm2jUTCXa41ZGo8PuWQsVeRtrJLV2oMl2x9zmdDkPtxU68vJx/PIRVq1jfnNZtCxxK2sQjqdoAcNruGqWceVPT9IbNNGdVs+w4UYJDx8w8dibwx9f4jdPMmaMG9zKt6q2DTOCKtm4b07e4jSOmgBQVcWs5Gjic2e59JWpXJbdzCuv8+1bHXcrNUTA9vlblUoNC9MlbDf3GJvblP6Ch/ebzWjkKB57ghUPIVU56FYqWu9NWsDVDVQPNa7c3mbuBW6B8QVlmb0flJbdD37E/T930K2MaL3NcyMrlfzVzJxvZHThC766UPyUqdMYMpSuTkIhWvYY85rMpx/fwcyZTrmln+7zKi3DmKb09c1IJknMqDdGAHZ28unp0rKTJK651im3MgfhYPe844oBa05nZPKu2LgkXcK2lnIydcit1CAc7J7TX8F05QxqRiUfY/tN3eKaFqcL1rq3RFQauz9yyq1Uf5htbllwS5Qk5qRGDAT43MQtblId4yYYJTzQlhysby698Q9OnHDKrcLrdFg5p7+yqaEpfeV2cy31lGShXo4fNZvRlq2sXeegW8nQlG1uWUFLb3doyQhhy25zwBalS9hq4jEWCrHyRf68Ohmtd8atfnaZtXy9jEqnKyYzupZQL4EuWj8iHjdlWGqYaWFgmsa777L8Pv65w3G38kbrrXSrstH6Pm/Q9USjABHZ6E0unGrHUndlMgp8yDg3N504wUMP89QzfHXJ2edW/1NmbVqLptJpwZJ0Rm0fmzqleXGyO03hUE5Xy8WLrFzJLx7gwEFn24S5Gfnsc8siWkDT0nRQ1OSrVdOi9BfMvCv29LBhPffey46dJFQH37eKTZm1bZ0nK9LoWqZM48wpkDh6kHCIETXFXp+b8fmMMU/7WgCiMtu2s3kTPb3OxjIKZ+Sz0S1LJVuSni53yETjfuRIZtQbJTzewdYt3HMPG9bno+UWt3IH4di4hlrFU2PGrJb95u6KzcnhwKrK6tVcuuRgDN78tD6fjW5ZRguYvxBflZGRyYDT5Dpn+47LoGVmyqzr3dLTiBpmNdB+CCQ+OUnXJcaM7ffgLy/y+mvsfMvZvmMrpsxW2i3NSmaNi9PLXuzvpwO6p5uN6/jJ3ezYgap6y62iU2Yr7ZZmrWM0LUnnm3tXjCts38q9d7F5EzHFi27pR/or07/lOC2gYR7DhiFH0WBfBjBNZdf7rF/H+XMWVaJttKDPxtt2ratrUfJXM7eRvXsALlzgi8+ZVMe+vaz/Cx0d5ioRl9NCk/x2r6tr7V1xMXv3GBm9uY3Tn9DaYkMl2kYryzDr3VLi1gJLRQg1ie1bSqlEPEGLvuvWW+lWXCEio8SsBTZuPFVVxjKDNlainRn5LXcrFicSIp6wtukRlXlzK39/vXRaeIgWySVkrXFLUQiHScSt7Q/TG4Eb1nDhvFOVaGdGfkvcikWRw8kVUK2k1bqXdS9x6lRZlYjnaEHqPawibmka0ShyOGMF1HyTvSuSjh9hwxoOtLqhEu3LiLz9YWW4pWlEZeSIsQhDgbjOwNPZz3h1PbveS8+K/Hq4lWp0DNAtkMPIEWPbFIqtXBWPUz2kTFTdQbZsYvsbxBS3VKK9tMizbr15t1SVWJRIJL0AQlFaSMhhhpe+sHYkwtZNbN1MRB5YJeJpWn13mTXvlqoiR4hFi21GlK+IwU7GXF4Cqnicd3by2st0XXJXJTpBK3dr+2JuqQmiMlEZjTLXnr14nqtmmWuva/zvPV5dx+efVaISGQS0sgbhFDwzEUcO979Wo+neo44jLF1WnNahNjau5li7GyvROVp6K7GYW4kEcphY1PRwnYJF/OBd7rofqf/m4plTvLqWD/9buUpk0NDKGSKQdaaiEJWJRfM0/cujBXx6mt3/4Zv5Nnz77DSbX+H9fxt9wcKtfM1yf3634gpyGEUpcZipuSKuehoNrksyi8Vo+5i3tvHxh2haRSuRQUYLJElbcUOfMxWFSIh4vPQh3KbX1dU/Tqhj4mQiEU51GK0YN1eiO2hl7jIL8VgyVovltDSJ82c5d9aySmRQ0kr2h8VkouE+u1VZTctDlegmWmiSn+5O1MQApvW5jRaDmBbgH1y0pMFNCwY0ZVa4ZTetzCECwi0P0KLcKbPCLWdo5Y3WC7fcS6uMKbPCLSdplTplVrjlMK2SpswKt5ynlTNEQLjlblp91+kQbrme1kB2mRVuOUCr7F1mhVvO0CI9e0W45QVaZewyK9xykhb9TJkVbrmUlh7pEG55hlbuIBzhlqtpYW6XWeGWW2j17Q8TbrmeFsV2mRVuuYtWsj9MuOURWgV2mRVuuZFWVrReuOV2WsmtPIRbHqFFkSmzwi2X0cq7br1wy720+p8yK9xyJa3ULrPCLW/QIs+UWeGWi2lljEsUbnmBVt9ovXDL9bQy+sOEW16g1d86HcItl9Iiz1Yewi0X00KT/g9sqsMe3LQMjgAAAABJRU5ErkJggg=='),
    'xxxhdpi': ('iVBORw0KGgoAAAANSUhEUgAAAMAAAADACAIAAADdvvtQAAASlElEQVR42u2dfZQV5X3HP3d2gOVtQRQCgtEFBJYFdgWx1ehJrSa1tZ6TtLUn5pxotNWStJpE22pyYpom1SZtxLYJghiIL0lITHxpYmKSJpEccppGBRaUl1UEESMIyN73O/dtpn/MvXtndu/unXnu21z29/zDZXbus7/fs9/5/J633zwha90cCGEXi8Jn1wcgNOwDjp+CFRr2gVK15aty3Fz2oqsqyhuDx6r8+OV0kFB1VZWzcLhfXpqoclWhSk00ulVqfoU0f+ohkOohkOohkOqhluoBdGGPsEdZPYAm7BH2KKsH0IU9wh5l9WAN9oGEPcIe/+op9oGEPcIeJfUAmrBH2KOsHix0YY+wR1k99jyQsEfYo6iewVGYsEfYo6IeLHseSNgj7FFSjz0KE/YIexTVMzgKE/YIe1TUY4/ChD3CHkX12Gthwh5hj6J6IKQLe4Q9yuoZHIUJe4Q9KurBvR9I2CPs8aeeITPRwh5hjz/1YKELe4Q9yuqBwT6QsEfY4189xT6QsEfYo6QerJAm7BH2KKvHOQoT9gh7fKun2AcS9gh7lNQD6MIeYY+ieko7EoU9wh7/7HFkpgp7hD3+2VPsAwl7hD1K7LEv6sIeYY8ae+yLmrBH2KPGHsdMtLBH2OOfPYPzQMIeYY8Ke+yLurBH2KPGHvuiJuwR9qixx65BF/YIe9TYMzgTLewR9qiwZ0huvLBH2OOPPfYHTdgj7FFjjyMrQ9gj7PHPHvuiJuwR9qixp5iVIewR9iixx5mVIewR9qioB/f7gYQ9wh5/6rGzMoQ9wh5F9VAuK0PYI+zxqh6GZWUIe4Q9PtRj58YLe4Q9iuqhXG68sEfY41U9w2aig8aetnEsfx8Lf49ps0hGOfYae7Zy7DVhTxDYU/ixde9if+yxGqWejllcv5a5XQwpRw+w41le+AGJqL9Z0Mazxwoke6yaqQcrVBRQ0NijtbHmG5zTzUjFSPDr77JtC4mYsKcp7HFkZQSw39Nz1WjqAdonc+VNfPpprlrDpA7p9zSy31O4aIFhaF7ZYzVQPcBFf4aX0j6ZKz/KZ57kD29gfHtQ2GMFkj01jFxmCMMgHCae0oI45ho3kXcvx3tpn8KffIy7Huf3P4CmCXvqyB4LkmnCAySS5K0hISwY7LHg7CVobfgt02Zy7Z3c8ShLLhb21J49pkXK4FSYZBLTGnJiYcDme86ch3KZM59b7uO2B+lcIeypDXtMk0SScJhECssa8lMtWOyxP3TMpMrSuZxb1/ORzzNjjrBHXT15WzoRDAOzvFVaEOeaJ3ZQfQmFWPk+PrOF+b3CHt/qyeeJJRgIYxhY1ihNpAWLPfb94ydRq9I2ju5LhD0+1JPLEY8zECGd9tJEWhDXucZNoIZl8Wphjyf1ZHLEYkQiGBnvTaQFiz1DTi6rSZm7kEnTXQbM6RT2uGrIZonEiEbJZPw+YFqw2FNz9dg+nn+By4CL/5Tb17NgubCHbIZIhEiMbFYNz1rw2FMHGS1a5Wqa/h10dvOpr7HmS8yaN0bZk8kQiRCNkc1XE9z1gLGnPhCyu0GDxhzoI5+jTWfZxXSt5jfP8szDRE+NFfakMyRT5PM16Rpqpzl77DJzLjNml4wxkhzeXxym6Vx6DV/4Fh+4hfZJpzN7TAvDYCBMLF4r9ThPLDx91TM8ilkh9m93/XR8O++/ji9+m/dfhz7udGOPZZFMEQ6TSJI3azapUSmxkObva65lFFvlqr9/R5l7pkzjgzdz9yZWvZdQ6HRgjwWpFKcGigtY1FY9xWF8MPc111xAoVDJqkN7SafK3/muedz8Oe5cx/k9LcyevEnKYGCARBLLqvFiTqXEwuaxp35RbOoZzO4sWZXLcWD3aPeft5g71vLJf2fuwhZjT94kniAcKVCn5kuB7qq0ILKnrlFs0Jj9Oyp/pWsld2/gb+7mzNktwJ68RSJBOIyRxrLqsg3B63FPTWSPVbcotmSVyxgvAgJCIVa9ly8+zIc+zqQpAWVPPk88QXiAlFH4SkPUM+TEwtOXPXZZ2EPbuJIxvztILOz1u7rOFR/knkdYtCJY7MnniMcJR0inve3vqaV6nCHstGaPXdonce7ikg2mRf9OfzVM6eCyPw4Ke3JZ4jHCEdKZCutCdVMPji2twcslrVMUc9rgMYo5y/KLCguITWRPNkcsSjRKOuNnb2Ht1YPruKcgsKfeEFq8ymWMgoCmdHDOApc7EyY2jj3ZLJEo0SjZrKc16bqqx7L7QGOEPXbpXFrI/rENOHmMk0f9Y6zH5c4V13Dz3zP9zPqyJ5slGiEaI5fz1tp1Z09xR2LQ2FPXBQ1dZ+EK119333bflSy9wOXXvt1ccgX/tolrb2Li5NqzJ50hEiYWdSybB4I9ZUMYQXqHRp26QStd61z7d/quYdFy2hxHRLz+Kok44ydw9bV8ZRNXX4s+rhbqsUjbyXtx8nl/u6kawh77i9pYYc9wAdm/bt+OQqqK9zKhnc7FJb9Mk/0vlXpIf3kjX97Ie64YYYTrRT3FZfN4EtP02dqNY4/j1OZgvr+nTmXeAqZOL/26RIwjr6lEMWcr7+1z/fSsWdxyO/+0lq7lPtUDqRQDYZKJ4ioEgWXPSMc9NZ09de5Kh0KlVVLbKoWx2NJelwt7+srcM/98Pv2v3PUvnHNeZfVYFkmDgTCpJKZZ6U8eCPYMhjCC+u6wekexogH7/HeD5i+hfWLJhaNvcupk+Tu7e7nnv1hzO2fMKN9EpkkyUZCOZaq2dhPYUy6xMAjsaUBPqGuly6pXXiKX9T+a63aZvW/XaMy79HLu28iHbmDS5FIT5U2SCSJhUuliyjAtxJ5RTiw8fdljl5lnc9bskjGZNAf3+Y9iPS4H9+yqcP/4CVzzF9z/ENf8OVob8TjhAVfKcKuxp2wICwJ7Qo3Q0BJ3os9e/1Fsaa/L1LLdoDIT2VO57gbWrueyy10b3FqQPY7EwmC+M7UBUWzQGIVu0LkLmDK15NfAKd464vW7s2bzD5/l/g10L29d9tg3aMFiT2PUYxMo5HDnUD+phO/R3JIVbozt8inibtau4x8/S8cZrcieIYmFY4Y9dpk6nbmdJXfyefp3+66ku8fl18u7fNcQCnHlH7H5m1x1tZ+tNYFgjyMrI1DssUKNg5DTr319vmsozQbZNbxUmDj2Wzo6uONOvnAvU6e2EHuGhbAgsKdh6gG6LnD5tcf/dOLsucw4q1RDIsGhA+r2XHwJX9vAu2a3CnuGJBYGiT2NkdGiFWh6yZijRwi/ozSYL+Z9ptPs+G1VJs2dx333M6WjJdjjPisjmOdU1LW0T2R+V8kYa9TJwBG7Qb1YFqkUkTCJONufr9aqOWfziU+2BHvsoo1F9pSiWK/LmD3+B/Ndyxmw8z5NLNj3EplMtVZdfnkhkAWbPXYN2lhkz5Bu0KAxe/33o2ecxbx3l/zKZNm7u1qrQiGWLg0+e2qSWNiy7LHL/CVMmFSy6tRJjh7xXUnPhS6/dr5YC8tagD2OEBbM87kaUHSdRcuqhVDvha4adm6v1irLYs/e4LOnGMICxZ4mRLFel1V7/PejV6xEays5+Go/8VhVJj33HMeOBZ89VSQW1v1swAYKaMjewv27fU8GTpnKgkUlB02TXTvV7XnrLf7jP1uCPc4QFiT2NBhC53QydVrp9ybiHPY/GdizyuWgchQ7fJhPfIporCXYUxRQMM8lbVgJhVja48rn2u1/Srr3QpeDagLa9mtuvY0TJ1qFPe5h/Bhkz9DBPOSyRMM8v813DctWMG5cyYUjhzlxwsfXEwm+9GXu/lxrsWfIiYXBOxO5YaW7l1yGaIRolFyO/bvJpP3VMKGdrm6XX33eIGRZbP0VN/4VP/lpC/V73H2gQLGn8eoBZs5m0tRCyjCQVpoM7LnQ9ZTv9BAH+/u59TY+/88cP94qY67h1Wpjmj2lofhqlzF9/pe0Vl7oaoTRu0Fvv8099/Cxj/PynlaZ7xlhsOzlTSXNOVG7saXHfSDLLv+94MVdTJxcquHESY68Uea2WIyNG7n+en7+i3Kpg63EHg+JhY1nj9UcANG7GtpKxhzoJxb1V0NbG8tWuPza7l7TSKfZsoUPf5gtW8hkW2Kdq6J6Rk8sbBZ7Qk2QUcd0zp1fMsY0VQbzF6xy+bWjWINl8qut3PhRNm4kHm+hda6K6oGQHjD2hJoJoUMHSsbsepH3/IHPbtAql1+7+jBNdu5k/QMcPNgq+3t8qQfQK+wrbY56mtGV7r2Ip75TskphUb1zAdOmEwkXaojH+eubeP1wvZrI8jYcqad6yiUWMibVAyzrRR9XsurNNzh+zPekdu8FLr+aoh4apx7KHHVgjUn1AO0TWbTUZVWf/7HYit7WyqmoUj1DsjLGKntcYzGHVX1+olguy5NPsPnrzVRPY9kz0omFY1U9ONdEi3sLvby8zB5k3fAR1n2VeHzssKfsiYUBUI/VPAEtWcbESaRSBRsGBjh8iPPmj/aVHdt58AEOHGihXNIaqgdCerDGXFZTCdTWxrJenv+NA0LbRxTQK/08tIGdOwKRS9ok9bgTC8e4egajmNO8st2g429z/1f42zWBUA/NVM9gCAuSeqxQswXkcLCvj1wOvdhKsSjf3cKT3y8kf41t9thFDxh7mt2V7lzA9BkMnCq4kEryyn6WLiOX5Yf/zaObiSU8t/Jpzh77W7qwZ+hkYM9Ktv68ZMz2Fzh5go3reftYsN7fEwD1lA1hAWBPcztDvat47hel/z72SOHlqa327rAGqGd4CGs2e0yTlOF7R2lty8rVbheC9674wKgHCz0o7DFNjBTptO+DB2pe8nnGjyeTad33FjZMPfZ2jmazJ5/HSJJJN78PFI3wvS08+TiZbBDVYwVOPYMhrEnqyeUxUoWA1ZS01MGSNnj6Cb7zGImE+ykX9oymHhz7gRqrnlyOlEE2PdpD1phimfzyf/j6Bt45OewpF/aMqh5XCGuYenI5jGTxxMbRa6h/2fkiD36VgwfLPeXCngrscYSwxqgnkyWVIJ/z6k9dy/69bHqA3X0jPOXCnsrscQzj662ebIZkknxuGJCaoZ433+CRh9i2Fcsa7Tx2YU8l9hSH8XVVT8bASJIz/flTp3LqHb65mZ88Qz4/8lMu7PHKHkcfqB45FekUhvvsNDz7kzFqLB0jxQ+cgyyEPdWzx0NWhkrTWKTTBeko+5NK1Uw6uRw/+xGPbWLgVIWmEfb4ZM9gCKtV01ikUxhG6Q1fCuyxb45HayAdy2Lbczz8IG+9Odp57MIeVfYMTyxUbZqCdFJYVm38OfF2terZ9zKb1vHybk9NI+xRYs+QEKbUNGaetEHawLJGeMqV/Dl+VF06rx9k8zpe+L9KB3EIe6pljzOE+W+afJ50iky6+IqJmvpz8BXyedra/Enn5HG+/Q1++kNMy2vTCHuqYI9jS6uvpjFzpJJk0hWMoAp/jCT7drFspVfpJOI8/ihPf8+DVcKemrHHvkH30TT5POkk6XQj/Hn2CU8CMlL86Ckef5Ro1F/TCHuqZo9dg+6pabJZ0gbZtCcjqIU///tL9r/EkuWjSefHT/H9bxEe8GaVsKfG7LE/hKxbLx2taXLZwtpn4/05YyZ33UtXz1DpHPsdP36Knz1ToI7fphH21Ig9hU/W311WvmlyGVIJcjkfRni0zHtVus6lV9KzmukzSMR54xA7fsur/Zimn6oCeaI2zclErvkD5hCQM2AVls2b5E8NhSjsqRt7ymVlZAyMVHGt0eefPIDqkX5Pffo9zhp0ABOyBkaSvNlkLAt7Woc99gedVIp0CstUbBphz1hlTzGEGYlAdAmFPa3GHvtfTb1phD1jmz3FtTBhj7BHVT3Fow6EPcIeJfXgSCwU9gh7fKsHH8c9CXuEPeWeVV3YI+xRVg+OEwuFPcIe3+qhXFaGsEfY41U9lY57EvYIeyo9q7qwR9ijrB7KnVgo7BH2+HhWdWGPsEdZPZQ57knYI+zxrB47K0PYI+xRVI/7uCdhj7DHp3rwllgo7BH2jGiMJuwR9iirp2JiobBH2FPBGE3YI+xRVo+9FibsEfYoqgcrpAl7hD3K6mGE456EPcIer8Zowh5hTzVNpAt7hD3VNJEm7BH2VNNEurBH2FNNE2nCHmFPNQ+YLuwR9lTTRJqwR9hTzQOmC3uEPYpNVNqRKOwR9ig8YDDScU/CHmGPt4Ytl5Uh7BH2eGKPfVEX9gh71Ngz+H4gYY+wR4U9Hk4sFPYIe0ZmT3EmWtgj7FFiz2BWhrBH2KPCHvuiJuwR9qixZ6SsDGGPsMcTexxZGcIeYY9/9hRnooU9wh4l9rhz44U9wh6f7HHkxgt7hD3+2WMXTdgj7FFjj13D/wNUuqgqnAOUmwAAAABJRU5ErkJggg=='),
}

ICON_BG_XML = ('<vector xmlns:android="http://schemas.android.com/apk/res/android"'
    ' xmlns:aapt="http://schemas.android.com/aapt"'
    ' android:width="108dp" android:height="108dp"'
    ' android:viewportWidth="108" android:viewportHeight="108">'
    '<path android:pathData="M0,0h108v108h-108z">'
    '<aapt:attr name="android:fillColor">'
    '<gradient android:startX="0" android:startY="0" android:endX="108" android:endY="108"'
    ' android:type="linear">'
    '<item android:offset="0" android:color="#FFFF8A00"/>'
    '<item android:offset="0.5" android:color="#FFFF3F63"/>'
    '<item android:offset="1" android:color="#FFFF0F6B"/>'
    '</gradient></aapt:attr></path>'
    '<path android:pathData="M0,0h108v30l-108,52z" android:fillColor="#1AFFFFFF"/>'
    '</vector>')

ICON_FG_XML = ('<vector xmlns:android="http://schemas.android.com/apk/res/android"'
    ' android:width="108dp" android:height="108dp"'
    ' android:viewportWidth="108" android:viewportHeight="108">'
    '<group android:translateX="41.1" android:translateY="42"'
    ' android:scaleX="3.32" android:scaleY="3.32"'
    ' android:pivotX="12.9" android:pivotY="12">'
    '<path android:fillColor="#FFFFFF" android:fillType="evenOdd"'
    ' android:pathData="' + ICON_M2_PATH + '"/>'
    '</group></vector>')

ADAPTIVE_XML = ('<?xml version="1.0" encoding="utf-8"?>\n'
    '<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android">'
    '<background android:drawable="@drawable/ic_launcher_background"/>'
    '<foreground android:drawable="@drawable/ic_launcher_foreground"/>'
    '</adaptive-icon>')


def apply_app_icon():
    """桌面启动图标换成 NZ（M2 图形 + 橙红渐变）；只动图标资源与清单的一行。"""
    res = jp(SRC, 'app/src/main/res')
    adir = os.path.join(res, 'mipmap-anydpi-v26')
    os.makedirs(adir, exist_ok=True)
    write_text(os.path.join(adir, 'ic_launcher.xml'), ADAPTIVE_XML)
    write_text(os.path.join(adir, 'ic_launcher_round.xml'), ADAPTIVE_XML)
    ddir = os.path.join(res, 'drawable')
    os.makedirs(ddir, exist_ok=True)
    write_text(os.path.join(ddir, 'ic_launcher_background.xml'), ICON_BG_XML)
    write_text(os.path.join(ddir, 'ic_launcher_foreground.xml'), ICON_FG_XML)
    for dens, b in ICON_B64.items():
        p = os.path.join(res, 'mipmap-' + dens)
        os.makedirs(p, exist_ok=True)
        with open(os.path.join(p, 'ic_launcher.png'), 'wb') as f:
            f.write(base64.b64decode(b))
    for dens in ('hdpi', 'xhdpi', 'xxhdpi', 'xxxhdpi'):
        p = os.path.join(res, 'drawable-' + dens)
        if os.path.isdir(p) and dens in ICON_B64:
            with open(os.path.join(p, 'app_icon.png'), 'wb') as f:
                f.write(base64.b64decode(ICON_B64[dens]))
    man = jp(SRC, 'app/src/main/AndroidManifest.xml')
    t = read_text(man)
    if '@mipmap/ic_launcher' not in t:
        t2 = t.replace('android:icon="@drawable/app_icon"',
                       'android:icon="@mipmap/ic_launcher" android:roundIcon="@mipmap/ic_launcher_round"')
        if t2 == t:
            t2 = re.sub(r'android:icon="@[^"]*"',
                        'android:icon="@mipmap/ic_launcher" android:roundIcon="@mipmap/ic_launcher_round"',
                        t, count=1)
        write_text(man, t2)
    if '@mipmap/ic_launcher' not in read_text(man):
        raise RuntimeError('桌面图标指向写入失败')
    print('  + 桌面图标：NZ（M2 速度条）+ 橙红渐变，adaptive + %d 档 PNG' % len(ICON_B64))


BTN_ICON['play_download'] = 'v_download'


def write_icons():
    ddir = jp('app/src/main/res/drawable')
    os.makedirs(ddir, exist_ok=True)
    for name, xml in ICONS.items():
        xml = re.sub(r'android:(width|height)="[0-9.]+dp"',
                     'android:\\1="' + ICON_SIZE + '"', xml)
        # 重播：环形箭头中间是空的，视觉重量比同排实心图标轻，实测看着小一号。
        # 内层放大 1.136 → 1.28（约 +12.7%），外接框仍在 23dp 画布内，不会被裁。
        if name == 'v_replay':
            xml = xml.replace('android:scaleX="1.136" android:scaleY="1.136"',
                              'android:scaleX="1.28" android:scaleY="1.28"', 1)
        write_text(os.path.join(ddir, name + '.xml'), xml)
    # 弹幕“已开启”图标：左下角一个小对号，画布/尺寸不变
    base_danmu = ICONS.get('v_danmu', '')
    if base_danmu:
        mark = ('<path android:pathData="M58,292 L74,308 L104,268"'
                ' android:strokeColor="#FFFFFF" android:strokeWidth="18"'
                ' android:fillColor="@android:color/transparent"/>')
        on_xml = base_danmu.replace('</vector>', mark + '</vector>', 1)
        on_xml = re.sub(r'android:(width|height)="[0-9.]+dp"',
                        'android:\\1="' + ICON_SIZE + '"', on_xml)
        write_text(os.path.join(ddir, 'v_danmu_on.xml'), on_xml)
    log('图标写入 %d 个（自包含，不引用任何外部资源）' % (len(ICONS) + 1))


# ---------------------------------------------------------------- 布局
def find_id(root, rid):
    for e in root.iter():
        if e.get(A + 'id') == '@+id/' + rid:
            return e


def parents(root):
    return {c: p for p in root.iter() for c in p}


def style_button(e, icon):
    e.set(A + 'layout_width', 'wrap_content')
    e.set(A + 'layout_height', 'wrap_content')
    e.set(A + 'gravity', 'top|center_horizontal')
    e.set(A + 'textSize', TEXT_SIZE)
    e.set(A + 'fontFamily', 'sans-serif-light')
    e.set(A + 'includeFontPadding', 'false')
    e.set(A + 'singleLine', 'true')
    e.set(A + 'textColor', '@android:color/white')
    e.set(A + 'background', '@null')
    e.set(A + 'drawablePadding', '0dp')
    e.set(A + 'paddingLeft', PAD_LR)
    e.set(A + 'paddingTop', PAD_TB)
    e.set(A + 'paddingRight', PAD_LR)
    e.set(A + 'paddingBottom', PAD_TB)
    if icon:
        e.set(A + 'drawableTop', '@drawable/' + icon)


def apply_layout():
    ET.register_namespace('android', NS)
    path = jp(LAYOUT)
    tree = ET.parse(path)
    root = tree.getroot()
    pm = parents(root)

    bottom = find_id(root, 'bottom_container')
    if bottom is not None:
        # 上游 vs_20 = 20mm（≈75dp），竖屏两侧被吃掉 15cm 视野；改为按横/竖屏取值的 dimen
        bottom.set(A + 'paddingLeft', '@dimen/tk_row_pad_lr')
        bottom.set(A + 'paddingRight', '@dimen/tk_row_pad_lr')
    group = find_id(root, 'play_btn_group')
    if bottom is None or group is None:
        fail('布局结构不符：缺少 bottom_container / play_btn_group')

    # ① 拆掉上游那层横向滚动，把按钮组提到 bottom_container 里
    hsv_old = pm.get(group)
    if hsv_old is not None and hsv_old.tag == 'HorizontalScrollView':
        par = pm[hsv_old]
        idx = list(par).index(hsv_old)
        margin_top = hsv_old.get(A + 'layout_marginTop')
        par.remove(hsv_old)
        if margin_top:
            group.set(A + 'layout_marginTop', margin_top)
        par.insert(idx, group)
        # 整排按钮统一按盒子居中对齐，不吃文字基线：
        # 片头/片尾外面套了一层容器（把 00:00 叠在图标位），容器没有文字基线，
        # 与按基线排的普通按钮必然差一截（就是那 11/24px）。关掉基线对齐后，
        # 全排只按一种规则摆，四枚汉字自然与「重置」同一条线，不用任何运行时补偿。
        group.set(A + 'baselineAligned', 'false')
        pm = parents(root)

    # ② 竖屏放不下时可左右滑动：外层横向滚动，撑满时按钮仍居中
    par = pm[group]
    idx = list(par).index(group)
    margin_bottom = group.get(A + 'layout_marginBottom')
    par.remove(group)
    hsv = ET.Element('HorizontalScrollView')
    hsv.set(A + 'layout_width', 'match_parent')
    hsv.set(A + 'layout_height', 'wrap_content')
    hsv.set(A + 'fillViewport', 'true')
    hsv.set(A + 'scrollbarAlwaysDrawHorizontalTrack', 'false')
    hsv.set(A + 'scrollbars', 'none')
    hsv.set(A + 'overScrollMode', 'never')
    hsv.set(A + 'focusable', 'false')
    hsv.set(A + 'descendantFocusability', 'afterDescendants')
    hsv.append(group)
    par.insert(idx, hsv)
    if margin_bottom:
        hsv.set(A + 'layout_marginBottom', margin_bottom)
        group.attrib.pop(A + 'layout_marginBottom', None)
    group.set(A + 'layout_width', 'wrap_content')
    group.set(A + 'gravity', 'center')
    group.set(A + 'clipChildren', 'false')
    group.set(A + 'clipToPadding', 'false')
    pm = parents(root)
    log('按钮组外层加横向滚动（竖屏可左右滑，横屏撑满居中）')

    # ③ 顺序：进度条行 → 滚动按钮组 → 解析行
    seek_row = pm.get(find_id(root, 'curr_time'))
    block_parse = find_id(root, 'parse_root')
    for e in (seek_row, hsv, block_parse):
        if e is not None and e in list(bottom):
            bottom.remove(e)
    pos = 0
    for e in (seek_row, hsv, block_parse):
        if e is not None:
            bottom.insert(pos, e)
            pos += 1
    log('底部顺序：进度条 → 滚动按钮组 → 解析行')

    # ③ 上集放到下集左边
    pre, nxt = find_id(root, 'play_pre'), find_id(root, 'play_next')
    if pre is not None and nxt is not None:
        i, j = list(group).index(pre), list(group).index(nxt)
        if i > j:
            group.remove(pre)
            group.insert(j, pre)
            log('上集已在下集左边')

    # ③.5 底栏贴底加固：把 bottom_container 套进一层 match_parent 的垂直锚（gravity=bottom）。
    # 上游只靠 rootView 的 layout_gravity="bottom" 定位；一旦根容器高度/重力被别处改动
    # （旋屏后实机出现过底栏浮在半空），底栏就跟着走。套一层和父等高、自身居底的锚，
    # 底栏与父容器底边强绑定，不再依赖同级重力。
    par = pm.get(bottom)
    if par is not None and par.tag == 'FrameLayout' and par.get(A + 'id') != '@+id/tk_bottom_anchor':
        idx = list(par).index(bottom)
        par.remove(bottom)
        anc = ET.Element('LinearLayout')
        anc.set(A + 'id', '@+id/tk_bottom_anchor')
        anc.set(A + 'layout_width', 'match_parent')
        anc.set(A + 'layout_height', 'match_parent')
        anc.set(A + 'orientation', 'vertical')
        anc.set(A + 'gravity', 'bottom')
        anc.append(bottom)
        bottom.attrib.pop(A + 'layout_gravity', None)
        par.insert(idx, anc)
        pm = parents(root)
        log('底栏贴底加固：bottom_container 套进 match_parent 居底锚')

    # ④ 按钮文字
    for rid, text in RENAME.items():
        e = find_id(root, rid)
        if e is not None:
            e.set(A + 'text', text)

    # ⑤ 空按钮：视轨 / 搜弹幕 压 0dp 隐藏；片头尾小标签隐藏
    for rid in ('video_track_select', 'danmu_search_ui', 'play_time_start_end_text', 'play_label'):
        e = find_id(root, rid)
        if e is not None:
            e.set(A + 'layout_width', '0dp')
            e.set(A + 'layout_height', '0dp')
            e.set(A + 'visibility', 'gone')

    # ⑥.5 新增「更多」入口（竖屏可见、横屏隐藏）：弹窗收纳硬解/音轨/重播/重置/默认播放器/视轨
    if not any((e.get(A + 'id') or '').replace('@+id/', '') == 'play_more' for e in list(group)):
        more_btn = ET.Element('TextView')
        more_btn.set(A + 'id', '@+id/play_more')
        more_btn.set(A + 'text', '更多')
        more_btn.set(A + 'singleLine', 'true')
        group.append(more_btn)

    # ⑥ 逐按钮：图标 + 统一汉字 + 去底
    styled = 0
    for e in list(group):
        if e.tag != 'TextView':
            continue
        rid = (e.get(A + 'id') or '').replace('@+id/', '')
        if rid in ('video_track_select', 'danmu_search_ui', 'play_time_start_end_text', 'play_label'):
            continue
        style_button(e, BTN_ICON.get(rid))
        styled += 1
    log('按钮统一样式 %d 个（图标 %s、汉字 %s、无底、左右居中）' % (styled, ICON_SIZE, TEXT_SIZE))

    # ⓪ 进度条收边 / 时间框宽度：竖屏单独覆盖（条尽量长、贴两边）
    # 注意：这里写出的 tk_time_ts / tk_row_pad_lr 必须与 apply_static_ui 的最终值保持一致
    #       （14dp / 24dp）。以前写的是 16dp / 35dp，靠 static_ui 后跑覆盖掉才没出事，
    #       一旦 static_ui 因幂等跳过，第二次跑就会把字号和边距悄悄放大。
    for rel, inset, minw, rowpad in (('values', '0dp', '0dp', '24dp'), ('values-port', '0dp', '0dp', '5dp')):
        d = os.path.join(SRC, 'app/src/main/res', rel)
        os.makedirs(d, exist_ok=True)
        xml = ('<?xml version="1.0" encoding="utf-8"?>\n<resources>\n'
               + '    <dimen name="tk_seek_inset">' + inset + '</dimen>\n'
               + '    <dimen name="tk_time_minw">' + minw + '</dimen>\n'
               + '    <dimen name="tk_time_ts">' + ('14dp' if rel == 'values' else '10dp') + '</dimen>\n'
               + '    <dimen name="tk_row_pad_lr">' + rowpad + '</dimen>\n'
               + '    <dimen name="tk_time_gap">' + ('0.5dp' if rel == 'values' else '0.6dp') + '</dimen>\n'
               + '    <dimen name="tk_btn_gap">3dp</dimen>\n'
               + '</resources>\n')
        open(os.path.join(d, 'tk_dimens.xml'), 'w', encoding='utf-8').write(xml)
    log('进度条收边：横屏边 35dp / 竖屏边 5dp；条与时间 横屏0.5dp / 竖屏0.6dp')

    # ⑦ 进度条行：上下居中、左右各收 24dp、时间紧贴条两端
    if seek_row is not None:
        seek_row.set(A + 'gravity', 'center_vertical')
        seek_row.set(A + 'paddingLeft', '@dimen/tk_seek_inset')
        seek_row.set(A + 'paddingRight', '@dimen/tk_seek_inset')
        for c in list(seek_row):
            c.set(A + 'layout_gravity', 'center_vertical')
            if c.tag == 'SeekBar':
                c.set(A + 'layout_width', '0dp')
                c.set(A + 'layout_weight', '1')
                c.set(A + 'maxHeight', '2dp')
                c.set(A + 'thumbOffset', '0dp')
            else:
                c.set(A + 'layout_width', 'wrap_content')
                c.set(A + 'layout_weight', '0')
                c.set(A + 'gravity', 'center_vertical')
                c.set(A + 'textSize', '9dp')
                c.set(A + 'includeFontPadding', 'false')
        # 时间与条两端各 3dp、进度条下方到按钮排 -3dp、底板去掉、旋屏常显
        ct = find_id(root, 'curr_time'); tt = find_id(root, 'total_time')
        if ct is not None:
            ct.set(A + 'layout_marginEnd', '@dimen/tk_time_gap')
            ct.set(A + 'textSize', '@dimen/tk_time_ts')
            ct.set(A + 'textColor', '@android:color/white')
            ct.set(A + 'minWidth', '@dimen/tk_time_minw')
            ct.set(A + 'gravity', 'center_vertical|right')
        if tt is not None:
            tt.set(A + 'layout_marginStart', '@dimen/tk_time_gap')
            tt.set(A + 'textSize', '@dimen/tk_time_ts')
            tt.set(A + 'textColor', '#B3FFFFFF')
            tt.set(A + 'minWidth', '@dimen/tk_time_minw')
            tt.set(A + 'gravity', 'center_vertical|left')
        seek_row.set(A + 'layout_marginBottom', '3dp')
        bottom.set(A + 'background', '@null')
        sub = find_id(root, 'subtitle_view')
        if sub is not None:
            sub.set(A + 'layout_marginBottom', '104dp')
            log('字幕：底部抬高 104dp，不再压住按钮')
        lp = find_id(root, 'landscape_portrait')
        if lp is not None: lp.set(A + 'visibility', 'gone')
        log('间距：时间↔条 3dp、条↔按钮排 5dp；底板去掉；旋屏按画面自动显示')

    # ⑧ 片头 / 片尾：上格 00:00（占图标位）+ 下格汉字，恢复周一那版的双层观感；
    #     容器内边距与普通按钮逐项相同（上 4dp / 下 0dp / 左右 6dp），
    #     于是容器高 = 4dp + 23dp 槽 + 一行 8dp 汉字，与别的按钮等高，
    #     汉字底边天然落在同一条线上，不再需要任何负 margin / 平移补偿。
    for rid, slot_id, text in (('play_time_start', 'tk_slot_start', '片头'),
                               ('play_time_end', 'tk_slot_end', '片尾')):
        # 幂等：已经包出过容器就直接跳过，否则第二遍会在外面再套一层
        if find_id(root, slot_id) is not None:
            continue
        node = find_id(root, rid)
        if node is None or node.tag != 'TextView':
            continue
        par = pm[node]
        idx = list(par).index(node)

        box = ET.Element('LinearLayout')
        box.set(A + 'orientation', 'vertical')
        box.set(A + 'gravity', 'center_horizontal')
        box.set(A + 'layout_width', 'wrap_content')
        box.set(A + 'layout_height', 'wrap_content')
        # 左右内边距收到槽里：34dp = 槽宽 34dp + 0 + 0，容器总宽仍等于别的按钮那一格
        #（图标 23 + 左右 6），整排宽度和格距一个字不变。
        # 早先是“槽 30 + 左右各 2”，但 12dp 的 00:00 实测就占 30dp，零余量下居中会向两侧溢出，
        # 右边正好压到「重置」的图标 —— 所以把余量给到槽本身。
        box.set(A + 'paddingLeft', '0dp')
        box.set(A + 'paddingRight', '0dp')
        box.set(A + 'paddingTop', '4dp')
        box.set(A + 'paddingBottom', '0dp')
        box.set(A + 'layout_marginEnd', '@dimen/tk_btn_gap')
        box.set(A + 'layout_marginRight', '@dimen/tk_btn_gap')

        # 上格：23dp 图标槽里放 00:00，字顶贴槽顶
        # 实拍标定：居中放时 12dp 字被字体上下留白顶到偏下（量到比旁格图标中线低 15px≈6dp）。
        # 槽内居中能上移的极限就是 4.5dp（贴顶），因此这里直接贴顶，把剩余偏差压到 1.5dp；
        # 槽高仍 23dp，下面汉字的落点完全不受影响。
        slot = ET.SubElement(box, 'TextView')
        slot.set(A + 'id', '@+id/' + slot_id)
        slot.set(A + 'layout_width', '34dp')
        slot.set(A + 'layout_height', ICON_SIZE)
        slot.set(A + 'minWidth', '34dp')
        slot.set(A + 'gravity', 'top|center_horizontal')
        slot.set(A + 'textSize', '12dp')
        slot.set(A + 'fontFamily', 'sans-serif-light')
        slot.set(A + 'includeFontPadding', 'true')
        slot.set(A + 'singleLine', 'true')
        slot.set(A + 'textColor', '@android:color/white')
        slot.set(A + 'text', '00:00')

        # 下格：汉字，与普通按钮汉字同一套字号/留白/重力
        node.attrib.clear()
        node.set(A + 'id', '@+id/' + rid)
        node.set(A + 'layout_width', 'wrap_content')
        node.set(A + 'layout_height', 'wrap_content')
        node.set(A + 'paddingLeft', '0dp')
        node.set(A + 'paddingRight', '0dp')
        node.set(A + 'paddingTop', '0dp')
        node.set(A + 'paddingBottom', '0dp')
        node.set(A + 'gravity', 'center_horizontal')
        node.set(A + 'textSize', TEXT_SIZE)
        node.set(A + 'singleLine', 'true')
        node.set(A + 'textColor', '@android:color/white')
        node.set(A + 'text', text)
        node.set(A + 'includeFontPadding', 'false')
        # 与其它按钮的差来自两处：① 这套是「时间格 + 汉字」两个子项堆叠，其它按钮是
        # 「图标 + 汉字」同一控件内绘制，字体行高取整口径不同；② 负边距在纵向 LinearLayout 里
        # 只兑现一半（容器 wrap_content 高度同步缩短）。
        # 实拍标定：-2dp 时汉字仍低 3px（1.2dp，density 2.5），故取 -3.5dp，剩 0～1px 不可见。
        node.set(A + 'layout_marginTop', '-3.5dp')

        par.remove(node)
        box.append(node)
        par.insert(idx, box)

    for rid, slot_id in (('play_time_start', 'tk_slot_start'), ('play_time_end', 'tk_slot_end')):
        sl = find_id(root, slot_id)
        n2 = find_id(root, rid)
        if sl is None or n2 is None:
            fail('片头/片尾双层结构没生成：' + rid)
        if sl.get(A + 'layout_width') != '34dp':
            fail('片头/片尾 上格宽度没归一（会突出一块）：' + rid)
        if sl.get(A + 'layout_height') != ICON_SIZE or sl.get(A + 'gravity') != 'top|center_horizontal':
            fail('时间格没落进 %s 图标槽并居中：%s' % (ICON_SIZE, slot_id))
        if n2.get(A + 'includeFontPadding') != 'false' or n2.get(A + 'textSize') != TEXT_SIZE:
            fail('汉字字号/字体留白与按钮汉字不一致：' + rid)
        if n2.get(A + 'layout_marginTop') != '-3.5dp':
            fail('汉字上提量不是 -3.5dp（会与其它按钮汉字错开）：%s = %s' % (rid, n2.get(A + 'layout_marginTop')))
    # 防裁：底栏这一串默认会裁掉超出边界的子视图，格子高度差 1–2dp 就会切掉半个汉字
    for _nid in ('bottom_container', 'play_btn_group'):
        nb = find_id(root, _nid)
        if nb is not None:
            nb.set(A + 'clipChildren', 'false')
            nb.set(A + 'clipToPadding', 'false')
    for _par in root.iter():
        if _par.tag == 'HorizontalScrollView':
            _par.set(A + 'clipChildren', 'false')
            _par.set(A + 'clipToPadding', 'false')
    for rid, _slot in (('play_time_start', 'tk_slot_start'), ('play_time_end', 'tk_slot_end')):
        _b = [e for e in root.iter() if find_id(e, rid) is not None]
        if _b:
            _b[0].set(A + 'clipChildren', 'false')
            _b[0].set(A + 'clipToPadding', 'false')

    log('片头/片尾：上格 00:00（%s 槽居中）+ 下格 %s 汉字，容器内边距 4/0 与全排等高' % (ICON_SIZE, TEXT_SIZE))

    tree.write(path, encoding='utf-8', xml_declaration=True)

    # 轨道再细一档：3dp -> 2dp
    seek_drawable = jp('app/src/main/res/drawable/shape_player_control_vod_seek.xml')
    if os.path.isfile(seek_drawable):
        sd = read_text(seek_drawable).replace('android:height="3dp"', 'android:height="2dp"')
        write_text(seek_drawable, sd)
        log('进度条轨道：3dp -> 2dp')


# ---------------------------------------------------------------- Java
TIME_PATCH = [
    # tk：双层恢复 —— 按钮自身只显示汉字，时间写到同一容器里的 tk_slot_* 节点
    ('mPlayerTimeStartBtn.setText(start == 0 ? "片头" : stringForTime(start * 1000));',
     'mPlayerTimeStartBtn.setText("片头"); tkSetSlotText(R.id.tk_slot_start, start == 0 ? "00:00" : stringForTime(start * 1000));'),
    ('mPlayerTimeSkipBtn.setText(end == 0 ? "片尾" : stringForTime(end * 1000));',
     'mPlayerTimeSkipBtn.setText("片尾"); tkSetSlotText(R.id.tk_slot_end, end == 0 ? "00:00" : stringForTime(end * 1000));'),

    ('Toast.makeText(getContext(), "已移除视频广告 "+M3u8.currentAdCount+" 条", Toast.LENGTH_SHORT).show();',
     '// 静默：不再弹出广告过滤条数提示'),
]

HELPERS = '''
    // 上格时间：片头/片尾按钮只显示汉字，00:00 写在同一容器里的 tk_slot_* 节点
    private void tkSetSlotText(int sid, String t) {
        try {
            android.view.View btn = (sid == R.id.tk_slot_start) ? mPlayerTimeStartBtn : mPlayerTimeSkipBtn;
            android.view.View slot = null;
            android.view.ViewParent p = (btn == null) ? null : btn.getParent();
            if (p instanceof android.view.ViewGroup) slot = ((android.view.ViewGroup) p).findViewById(sid);
            if (slot == null) slot = findViewById(sid);
            if (slot instanceof android.widget.TextView) ((android.widget.TextView) slot).setText(t);
        } catch (Throwable ignored) {
        }
    }

    // 切播放器/切解码后会 replay 重建 player，标签可能被刷回旧值 → 延迟再同步一次
    private void tkRefreshCfgView() {
        try {
            if (myHandle != null) {
                myHandle.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        updatePlayerCfgView();
                    }
                }, 500);
            }
        } catch (Throwable ignored) {
        }
    }

'''


SHORT_NAMES = [('"EXO播放器"', '"EXO"'), ('"IJK播放器"', '"IJK"'), ('"MX播放器"', '"MX"'),
               ('"Reex播放器"', '"Reex"'), ('"Kodi播放器"', '"Kodi"'), ('"VLC播放器"', '"VLC"'), ('"附近TVBox"', '"TVBox"')]


BUILTIN_ADS = ['mimg.0c1q0l.cn', 'mc.usihnbcq.cn', 'mg.g1mm3d.cn', 'mscs.svaeuzh.cn',
    'tp.vinuxhome.com', 'www.baihuillq.com', 'stj.v1vo.top', 'img.mosflower.cn', 'tips.gamevvip.com',
    'ehwe.yhdtns.com', 'xdn.cqqc3.com', 'www.jixunkyy.cn', 'sp.chemacid.cn', 'xg.gars57.cn',
    'k.jinxiuzhilv.com', 'ppl.xunzhuo123.com', 'xomk.jiangjunmh.top', 'img.xunzhuo123.com',
    'xg.huataisangao.cn', 'thy.dacedsfa.cn', 'xg.whsbpw.cn', 'f5w.as12df.top', 'www.92424.cn',
    'k.wudejia.com', 'vivovip.mmszxc.top', 'qiu.xixiqiu.com', 'wofwk.aoidf3.com',
    'xc.hubeijieshikj.cn', 'tj.tianwenhu.com', 'vip.ffzyad.com', 'ae01.alicdn.com']

BUILTIN_BLK = [{'name': '暴风', 'hosts': ['bfzy', 'bfbfvip', 'bfengbf'], 'regex': ['#EXTINF.*?\\s+.*?adjump.*?\\.ts']}, {'name': '量子', 'hosts': ['vip.lz', 'hd.lz', '.cdnlz'], 'regex': ['#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:7\\.166667,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXTINF.*?\\s+.*?08646.*?\\.ts', '#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF.*?6\\.667,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXTINF.*?\\s+.*?48234.*?\\.ts', '#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF.*?7\\.067,[\\s\\S]*?#EXT-X-DISCONTINUITY', '17.19', '19.63']}, {'name': '非凡', 'hosts': ['vip.ffzy', 'hd.ffzy', 'super.ffzy', 'cachem3u8.2s0'], 'regex': ['#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:6\\.400000,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:6\\.666667,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXTINF.*?\\s+.*?1171(057).*?\\.ts', '#EXTINF.*?\\s+.*?6d7b(077).*?\\.ts', '#EXTINF.*?\\s+.*?6718a(403).*?\\.ts', '17.99', '14.45']}, {'name': '索尼', 'hosts': ['suonizy'], 'regex': ['#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:1\\.000000,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXTINF.*?\\s+.*?p1ayer.*?\\.ts', '#EXTINF.*?\\s+.*?\\/video\\/original.*?\\.ts']}, {'name': '快看', 'hosts': ['kuaikan'], 'regex': ['#EXT-X-KEY:METHOD=NONE\\r*\\n*#EXTINF:5,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXT-X-KEY:METHOD=NONE\\r*\\n*#EXTINF:2\\.4,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXT-X-KEY:METHOD=NONE\\r*\\n*#EXTINF:1\\.467,[\\s\\S]*?#EXT-X-DISCONTINUITY']}, {'name': 'leshiyun', 'hosts': ['leshiyuncdn'], 'regex': ['15.92']}, {'name': '看影网', 'hosts': ['fentvoss'], 'regex': ['38.68', '38.12', '38.80', '30.08', '44.00', '36.80', '40.68', '29.08', '29.28', '24.88']}, {'name': '1080zyk', 'hosts': ['high24-playback', 'high20-playback', 'yzzy.play', 'yzzy-dy'], 'regex': ['16.63', '17.66']}, {'name': 'ikun', 'hosts': ['bfikuncdn'], 'regex': ['#EXTINF.*?\\s+.*?XR8pDxQk.*?\\.ts', '#EXTINF.*?\\s+.*?p5XQill8.*?\\.ts']}, {'name': '黑木耳hmr', 'hosts': ['hmrvideo'], 'regex': ['#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:3\\.366667,[\\s\\S]*?#EXT-X-DISCONTINUITY']}, {'name': 'ryplay', 'hosts': ['cdn.ryplay'], 'regex': ['#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:6\\.633333,[\\s\\S]*?#EXT-X-DISCONTINUITY', '#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:8\\.333333,[\\s\\S].*?\\.ts', '#EXTINF:2\\.933333,[\\s\\S].*?\\.ts']}, {'name': '555DM', 'hosts': ['cqxfjz'], 'regex': ['10.56']}, {'name': '海外看', 'hosts': ['haiwaikan'], 'regex': ['10.0099', '10.3333', '16.0599', '8.1748', '10.85']}, {'name': '磁力广告', 'hosts': ['magnet'], 'regex': ['更多', '社 區', 'x u u', '最 新', '更 新', '社 区', '有趣', '有 趣', '英皇体育', '全中文AV在线', '澳门皇冠赌场', '哥哥快来', '美女荷官', '裸聊', '新片首发', 'UUE29']}, {'name': '星星ulivetv', 'hosts': ['aws.ulivetv.net', 'ulivetv'], 'regex': ['#EXT-X-DISCONTINUITY\\r*\\n*#EXTINF:8,[\\s\\S]*?#EXT-X-DISCONTINUITY', '8.1748']}, {'name': '一起看yqk88', 'hosts': ['yqk88'], 'regex': ['#EXT-X-CUE-IN', '18.4', '15.1666', '16.5333']}, {'name': '农民toutiao', 'hosts': ['toutiaovod.com', 'toutiao'], 'regex': ['video/tos/cn']}, {'name': '通用-插片结构', 'hosts': ['*'], 'regex': ['#EXT-X-DISCONTINUITY|#EXTINF:\\s*([0-4]\\.\\d+|5\\.0),\\s*\\n*[^#]', '#EXT-X-CUE-OUT']}]

BUILTIN_PAGE_KW = ['ae01.alicdn.com', 'tips.gamevvip.com']

BUILTIN_PAGE_RE = []

BUILTIN_PAGE_SEL = ["iframe[src*='ads']", "iframe[src*='pop']", "script[src*='cnzz']", "img[src*='ae01.alicdn']"]

BUILTIN_STREAM_RE = [r'#EXT-X-DISCONTINUITY[^#]*#EXTINF[^#]*adjump', r'#EXT-X-DISCONTINUITY[^#]*#EXTINF[^#]*p1ayer', r'#EXTINF:\s*([0-4]\.\d+|5\.0),.*?(\/ad\/|_ad_|preroll|midroll|postroll)']


# 播放页浮层广告文案（娱乐城/博彩/体彩/真人视讯这类，正常影视站不会这么写）
BUILTIN_PAGE_TEXT = ["娱乐城", "博彩", "时时彩", "六合彩", "百家乐", "真人荷官", "体育投注", "滚球",
                     "首存", "注册送", "优惠彩金", "电子游艺", "线上赌场", "AG真人", "沙巴体育",
                     "威尼斯人", "新葡京", "澳门赌场", "老虎机", "棋牌游戏", "彩票代购", "体彩"]



ADRULE_JAVA = r"""package com.github.tvbox.osc.util;

import com.github.catvod.net.OkHttp;
import com.github.tvbox.osc.base.App;
import com.google.gson.Gson;
import com.google.gson.JsonArray;
import com.google.gson.JsonElement;
import com.google.gson.JsonObject;

import java.io.File;
import java.io.FileOutputStream;
import java.util.ArrayList;

/**
 * 去广告规则自动更新（轻量）：
 * 默认从 tvbox-server 的 tvbox.json 里只取 ads + rules 两段，24 小时最多拉一次，
 * 失败/404 静默，直接用本地缓存或内置规则，绝不影响播放。
 */
public class AdRuleUpdater {

    private static final String RULES_URL = "https://raw.githubusercontent.com/nzsm/tvbox-server/main/tvbox.json";
    private static final long INTERVAL = 24L * 60L * 60L * 1000L;
    private static String lastApply = "";

    private static File cacheFile() {
        return new File(App.getInstance().getFilesDir(), "adrules.json");
    }

    /** VideoParseRuler 被 clearRule 之后调用，允许缓存规则重新套一遍 */
    public static void reset() {
        lastApply = "";
    }

    /** 启动/换源时同步套用本地缓存（不联网） */
    public static void loadCache() {
        try {
            if (!AdBlocker.enabled()) return;
            File f = cacheFile();
            if (!f.exists() || f.length() < 20) return;
            apply(FileUtils.read(f.getAbsolutePath()));
        } catch (Throwable ignored) {
        }
    }

    /** 24h 节流后台更新；开关关着就不更新 */
    public static void autoUpdate() {
        try {
            if (!AdBlocker.enabled()) return;
            File f = cacheFile();
            if (f.exists() && System.currentTimeMillis() - f.lastModified() < INTERVAL) return;
            new Thread(new Runnable() {
                @Override
                public void run() {
                    try {
                        String txt = OkHttp.string(RULES_URL, 15000);
                        if (txt == null || txt.length() < 20) return;
                        if (new Gson().fromJson(txt, JsonObject.class) == null) return;
                        File dst = cacheFile();
                        File tmp = new File(dst.getAbsolutePath() + ".tmp");
                        FileOutputStream fos = null;
                        try {
                            fos = new FileOutputStream(tmp);
                            fos.write(txt.getBytes("UTF-8"));
                            fos.flush();
                            if (dst.exists()) dst.delete();
                            tmp.renameTo(dst);
                            lastApply = "";
                            apply(txt);
                        } finally {
                            try { if (fos != null) fos.close(); } catch (Throwable ignored) {
                            }
                        }
                    } catch (Throwable ignored) {
                    }
                }
            }, "tk-adrules").start();
        } catch (Throwable ignored) {
        }
    }

    private static void apply(String txt) {
        try {
            if (txt == null || txt.equals(lastApply)) return;
            JsonObject root = new Gson().fromJson(txt, JsonObject.class);
            if (root == null) return;
            lastApply = txt;
            JsonArray ads = root.getAsJsonArray("ads");
            if (ads != null) {
                for (JsonElement e : ads) {
                    try {
                        String h = e.getAsString();
                        if (h == null || h.length() < 4) continue;
                        if (h.contains("google-analytics") || h.contains("googletagmanager") || h.contains("cnzz")) continue;
                        AdBlocker.addAdHost(h);
                    } catch (Throwable ignored) {
                    }
                }
            }
            JsonArray rules = root.getAsJsonArray("rules");
            if (rules == null) return;
            for (JsonElement e : rules) {
                try {
                    if (!e.isJsonObject()) continue;
                    JsonObject o = e.getAsJsonObject();
                    String name = o.has("name") ? o.get("name").getAsString() : "";
                    if (name.contains("proxy") || name.contains("嗅探") || name.contains("解析")) continue;
                    ArrayList<String> hosts = new ArrayList<>();
                    addStrings(hosts, o.get("hosts"));
                    addStrings(hosts, o.get("host"));
                    ArrayList<String> regex = new ArrayList<>();
                    addStrings(regex, o.get("regex"));
                    ArrayList<String> rule = new ArrayList<>();
                    addStrings(rule, o.get("rule"));
                    for (String h : hosts) {
                        if (!regex.isEmpty()) VideoParseRuler.addHostRegex(h, regex);
                        if (!rule.isEmpty()) VideoParseRuler.addHostRule(h, rule);
                    }
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
    }

    private static void addStrings(ArrayList<String> out, JsonElement e) {
        if (e == null || e.isJsonNull()) return;
        try {
            if (e.isJsonArray()) {
                for (JsonElement one : e.getAsJsonArray()) {
                    String v = one.getAsString();
                    if (v != null && v.length() > 0 && !out.contains(v)) out.add(v);
                }
            } else {
                String v = e.getAsString();
                if (v != null && v.length() > 0 && !out.contains(v)) out.add(v);
            }
        } catch (Throwable ignored) {
        }
    }
}
"""


def emit_adrules():
    """写 AdRuleUpdater.java + 挂载调用点（启动更新 / 换源套缓存 / 开关打开套缓存）"""
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/AdRuleUpdater.java'), ADRULE_JAVA)

    ap = jp('app/src/main/java/com/github/tvbox/osc/base/App.java')
    at = read_text(ap)
    anchor_app = '        FileUtils.cleanPlayerCache();'
    assert anchor_app in at, '锚点丢失：App cleanPlayerCache'
    if 'tkWipeOnNewBuild' not in at:
        wipe = (
            '    // tk：换包（versionName 变化）自动清上一版的显示/播放配置，避免残留和新代码打架' + chr(10)
            + '    private void tkWipeOnNewBuild() {' + chr(10)
            + '        try {' + chr(10)
            + '            String now = "";' + chr(10)
            + '            try {' + chr(10)
            + '                now = getPackageManager().getPackageInfo(getPackageName(), 0).versionName;' + chr(10)
            + '            } catch (Throwable ignored) {' + chr(10)
            + '            }' + chr(10)
            + '            if (now == null) now = "";' + chr(10)
            + '            String last = Hawk.get("tkBuildTag", "");' + chr(10)
            + '            if (last != null && last.equals(now)) return;' + chr(10)
            + '            String[] keys = {"doh_url", "doh_json", "m3u8_purify",' + chr(10)
            + '                    "show_preview", "parse_webview", "parse_default", "auto_switch_line",' + chr(10)
            + '                    "subtitle_text_size", "subtitle_time_delay", "subtitle_exo_scale",' + chr(10)
            + '                    "subtitle_exo_position", "danmu_open", "danmu_max_line", "danmu_speed",' + chr(10)
            + '                    "danmu_alpha", "danmu_size_scale", "danmu_random_color", "danmu_api",' + chr(10)
            + '                    "live_show_net_speed", "live_show_resolution", "live_show_time", "screen_display"};' + chr(10)
            + '            for (String k : keys) {' + chr(10)
            + '                try { Hawk.delete(k); } catch (Throwable ignored) {}' + chr(10)
            + '            }' + chr(10)
            + '            Hawk.put("tkBuildTag", now);' + chr(10)
            + '        } catch (Throwable ignored) {' + chr(10)
            + '        }' + chr(10)
            + '    }' + chr(10) + chr(10))
        at = at.replace('    private void initParams() {', wipe + '    private void initParams() {', 1)
        hawk_init = '        Hawk.init(this).build();'
        assert hawk_init in at, '锚点丢失：Hawk.init'
        at = at.replace(hawk_init,
                        hawk_init + chr(10) + '        tkWipeOnNewBuild();', 1)
        at = at.replace(anchor_app,
                        anchor_app + chr(10) + '        com.github.tvbox.osc.util.AdRuleUpdater.autoUpdate();', 1)
        log('换包清零：只清 DNS/去广告/显示/字幕/弹幕，播放器与画面比例设置保留')
    else:
        at = at.replace(anchor_app,
                        anchor_app + chr(10) + '        com.github.tvbox.osc.util.AdRuleUpdater.autoUpdate();', 1)
    write_text(ap, at)

    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    hc = read_text(ac)
    # 换源套用本地缓存（跟在内置规则后面，同一开关下）
    old1 = '            BuiltinAdRules.apply();'
    assert old1 in hc, '锚点丢失：ApiConfig apply'
    hc = hc.replace(old1, old1 + chr(10) + '            com.github.tvbox.osc.util.AdRuleUpdater.loadCache();', 1)
    hc = hc.replace('            VideoParseRuler.clearRule();',
                    '            VideoParseRuler.clearRule();' + chr(10) + '            com.github.tvbox.osc.util.AdRuleUpdater.reset();', 1)
    hc = hc.replace('if (!infoJson.has("rules")) VideoParseRuler.clearRule();',
                    'if (!infoJson.has("rules")) { VideoParseRuler.clearRule(); com.github.tvbox.osc.util.AdRuleUpdater.reset(); }', 1)
    old2 = '        if (Hawk.get(HawkConfig.M3U8_PURIFY, true)) BuiltinAdRules.apply();'
    assert old2 in hc, '锚点丢失：loadDefaultConfig apply'
    hc = hc.replace(old2,
                    old2 + chr(10) + '        if (Hawk.get(HawkConfig.M3U8_PURIFY, true)) com.github.tvbox.osc.util.AdRuleUpdater.loadCache();', 1)
    write_text(ac, hc)

    mf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/ModelSettingFragment.java')
    hf = read_text(mf)
    old3 = '                    com.github.tvbox.osc.util.BuiltinAdRules.apply();'
    assert old3 in hf, '锚点丢失：设置页 apply'
    hf = hf.replace(old3, old3 + chr(10) + '                    com.github.tvbox.osc.util.AdRuleUpdater.loadCache();', 1)
    write_text(mf, hf)

    log('去广告：内置规则 + 本地缓存 + 24h 自动更新（tvbox-server 的 ads/rules）')


def emit_builtin():
    """把仓库里的去广告规则固化成 BuiltinAdRules.java（不依赖订阅）"""
    esc = lambda v: v.replace('\\', '\\\\').replace('"', '\\"')

    def lit(items):
        return 'list(' + ', '.join('"%s"' % esc(i) for i in items) + ')'

    lines = [
        'package com.github.tvbox.osc.util;',
        '',
        'import java.util.ArrayList;',
        '',
        'public class BuiltinAdRules {',
        '',
        '    private static ArrayList<String> list(String... items) {',
        '        ArrayList<String> out = new ArrayList<>();',
        '        for (String s : items) out.add(s);',
        '        return out;',
        '    }',
        '',
        '    public static void apply() {',
    ]
    for a in BUILTIN_ADS:
        lines.append('        AdBlocker.addAdHost("%s");' % esc(a))
    for b in BUILTIN_BLK:
        adsRe = [r for r in b['regex'] if ('#EXTINF' in r or '#EXT-X-DISCONTINUITY' in r)]
        # 剔除"0-5 秒短分片一律当广告"这类通杀规则：它会把正片开头/低码率短切片一起删掉，
        # 表现就是广告放完、正片没了、不切换。只有带明确广告特征的才留。
        KEY_AD = ('adjump', 'p1ayer', 'preroll', 'midroll', 'postroll', '/ad/', '_ad_')
        keep = []
        for r in adsRe:
            if '[0-4]' in r and not any(k in r for k in KEY_AD):
                continue
            keep.append(r)
        adsRe = keep
        plain = [r for r in b['regex'] if not ('#EXTINF' in r or '#EXT-X-DISCONTINUITY' in r)]
        for host in b['hosts']:
            if adsRe:
                lines.append('        VideoParseRuler.addHostRegex("%s", %s);' % (esc(host), lit(adsRe)))
            if plain:
                lines.append('        VideoParseRuler.addHostRule("%s", %s);' % (esc(host), lit(plain)))
    for r in BUILTIN_STREAM_RE:
        lines.append('        M3u8.addGlobalRegex("%s");' % esc(r))
    for k in BUILTIN_PAGE_KW:
        lines.append('        AdBlocker.addUrlKeyword("%s");' % esc(k))
    for k in BUILTIN_PAGE_TEXT:
        lines.append('        AdBlocker.addPageTextKeyword("%s");' % esc(k))
    for r in BUILTIN_PAGE_RE:
        lines.append('        AdBlocker.addUrlRegex("%s");' % esc(r))
    for sel in BUILTIN_PAGE_SEL:
        lines.append('        AdBlocker.addPageSelector("%s");' % esc(sel))
    lines += ['    }', '}', '']
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/BuiltinAdRules.java'), chr(10).join(lines))


TK_ADAPTIVE = """    // 自适应重排已撤销：尺寸全部静态化到 dimen（按屏宽/方向自动生效），
    // 这里只留空方法当锚点，任何调用方都安全。
    private void tkAdaptiveUi() {
    }
"""




def apply_java():
    NL = chr(10)
    t = read_text(jp(VOD))
    # 幂等：这一套替换（片头尾时间标签、整块可点、旋屏文字）是一次性的，改过就整体跳过，
    # 否则第二次在同一棵树上跑会拿"已经替换后的文本"去找旧锚点，直接 sys.exit。
    if 'tkSetSlotText(R.id.tk_slot_start' in t and 'tkRefreshCfgView' in t and '旋屏");' in t:
        log('  = 按钮文字 / 片头尾 / 旋屏文字已改好，跳过')
        return

    for old, new in TIME_PATCH:
        if new in t:
            continue            # 已经换过：再跑一遍不会把同一处改两次
        if old not in t:
            fail('锚点丢失：' + old)
        t = t.replace(old, new, 1)

    anchor = '    private String getPlayerShortName(int playerType) {'
    if anchor not in t:
        fail('锚点丢失：getPlayerShortName')
    t = t.replace(anchor, HELPERS + anchor, 1)

    # 片头/片尾：① 保留上游"只能前半场设片头 / 后半场设片尾"的限制，设成功才提示
    #            ② 外包一层容器后点击命中区只剩下面那行小字 → 整块可点

    a1 = ('                    if (current > duration / 2) return;\n'
          '                    mPlayerConfig.put("st",current/1000);')
    b1 = ('                    if (current > duration / 2) return;\n'
          '                    mPlayerConfig.put("st",current/1000);')
    t = t.replace(a1, b1, 1)

    a2 = ('                    if (current < duration / 2) return;\n'
          '                    mPlayerConfig.put("et", (duration - current)/1000);')
    b2 = ('                    if (current < duration / 2) return;\n'
          '                    mPlayerConfig.put("et", (duration - current)/1000);')
    t = t.replace(a2, b2, 1)

    a3 = '        mPlayerTimeResetBtn = findViewById(R.id.play_time_reset);'
    b3 = ('        mPlayerTimeResetBtn = findViewById(R.id.play_time_reset);\n'
          '        // 片头/片尾外层是专用容器（内有 00:00 与汉字），整块可点；\n'
          '        //     注意父容器必须不是整排 group —— 布局里已保证是专用 LinearLayout。\n'
          '        for (final TextView b : new TextView[]{mPlayerTimeStartBtn, mPlayerTimeSkipBtn}) {\n'
          '            View wrap = (View) b.getParent();\n'
          '            if (wrap != null) {\n'
          '                wrap.setFocusable(true);\n'
          '                wrap.setClickable(true);\n'
          '                wrap.setOnClickListener(new OnClickListener() {\n'
          '                    @Override\n'
          '                    public void onClick(View v) { b.performClick(); }\n'
          '                });\n'
          '                wrap.setOnLongClickListener(new OnLongClickListener() {\n'
          '                    @Override\n'
          '                    public boolean onLongClick(View v) { b.performLongClick(); return true; }\n'
          '                });\n'
          '                b.setFocusable(false);\n'
          '            }\n'
          '        }')
    if a3 not in t:
        fail('锚点丢失：findViewById 段')
    t = t.replace(a3, b3, 1)
    log('片头/片尾：点击提示 + 整块可点')

    # 旋屏：Java 里 showButton=false 时会被再藏一次
    a4 = '        mLandscapePortraitBtn.setVisibility(showButton ? VISIBLE : GONE);'  # 保持上游自动判定
    b4 = a4  # 不再强改可见性：电视隐藏、竖屏视频/短视频才显示
    if a4 not in t:
        fail('锚点丢失：旋屏可见性')
    t = t.replace(a4, b4, 1)
    log('旋屏按钮：保持上游自动判定（电视/横屏视频不显示）')

    # 旋屏按钮文字别被横/竖屏状态改写，固定“旋屏”；硬解按钮常显
    for o1, n1 in (
        ('mLandscapePortraitBtn.setText("竖屏");', 'mLandscapePortraitBtn.setText("旋屏");'),
        ('mLandscapePortraitBtn.setText("横屏");', 'mLandscapePortraitBtn.setText("旋屏");'),
    ):
        if o1 not in t:
            fail('锚点丢失：' + o1)
        t = t.replace(o1, n1)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    if os.path.isfile(pf):
        h = read_text(pf)
        h = h.replace('mController.mLandscapePortraitBtn.setText("竖屏");',
                      'mController.mLandscapePortraitBtn.setText("旋屏");')
        write_text(pf, h)
    log('旋屏文字固定为“旋屏”、硬解常显')

    o5 = '        if (showButton) mLandscapePortraitBtn.setText(isPortrait ? "横屏" : "竖屏");'
    n5 = '        mLandscapePortraitBtn.setText("旋屏");'
    if o5 not in t:
        fail('锚点丢失：旋屏文字（showButton 处）')
    t = t.replace(o5, n5, 1)

    # ===== 安全 DNS：国内 2 家 + 国外 2 家；去广告默认开启 =====
    og = jp('app/src/main/java/com/github/tvbox/osc/util/OkGoHelper.java')
    if os.path.isfile(og):
        h = read_text(og)
        i0 = h.find('    private static final String dnsConfigJson = ')
        i1 = h.find(';', h.find('";', i0)) + 1
        if i0 == -1 or i1 <= i0:
            fail('锚点丢失：dnsConfigJson')
        new_dns = ('    private static final String dnsConfigJson = "["' + chr(10)
                   + '            + "{\\\"name\\\": \\\"腾讯\\\", \\\"url\\\": \\\"https://doh.pub/dns-query\\\"}, "' + chr(10)
                   + '            + "{\\\"name\\\": \\\"阿里\\\", \\\"url\\\": \\\"https://dns.alidns.com/dns-query\\\"}, "' + chr(10)
                   + '            + "{\\\"name\\\": \\\"Cloudflare\\\", \\\"url\\\": \\\"https://1.1.1.1/dns-query\\\", \\\"ips\\\": [\\\"1.1.1.1\\\", \\\"1.0.0.1\\\"]}, "' + chr(10)
                   + '            + "{\\\"name\\\": \\\"Google\\\", \\\"url\\\": \\\"https://dns.google/dns-query\\\", \\\"ips\\\": [\\\"8.8.8.8\\\", \\\"8.8.4.4\\\"]}"' + chr(10)
                   + '            + "]";')
        h = h[:i0] + new_dns + h[i1:]
        # DoH 解析失败自动回退系统 DNS（原来只有 tvbox_optimize.py 在做，重复且会被覆盖）
        old_lk = ('                Dns dns = dnsOverHttps != null ? dnsOverHttps : Dns.SYSTEM;' + chr(10) +
                  '                return  dns.lookup(hostname);')
        new_lk = ('                Dns dns = dnsOverHttps != null ? dnsOverHttps : Dns.SYSTEM;' + chr(10) +
                  '                try {' + chr(10) +
                  '                    return dns.lookup(hostname);' + chr(10) +
                  '                } catch (Throwable e) {' + chr(10) +
                  '                    return Dns.SYSTEM.lookup(hostname);' + chr(10) +
                  '                }')
        if 'Dns.SYSTEM.lookup(hostname)' not in h:
            if old_lk not in h:
                fail('锚点丢失：CustomDns.lookup')
            h = h.replace(old_lk, new_lk, 1)
        write_text(og, h)

    for rel, _ in (('ui/fragment/ModelSettingFragment.java', 2), ('ui/fragment/PlayFragment.java', 1)):
        fp = os.path.join(SRC, 'app/src/main/java/com/github/tvbox/osc', rel)
        if not os.path.isfile(fp):
            fail('缺失文件 ' + rel)
        txt = read_text(fp)
        txt = txt.replace('Hawk.get(HawkConfig.M3U8_PURIFY, false)', 'Hawk.get(HawkConfig.M3U8_PURIFY, true)')
        write_text(fp, txt)
    log('DNS：腾讯/阿里 + Cloudflare/Google；去广告（M3u8 净化）默认开启')


    # ===== 吸收 tvbox-server 的去广告 / DNS 规则 =====
    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    h = read_text(ac)

    # (1) ads 名单：完全保持上游原样（订阅 ads 照常合并，不做裁剪）


    # (3) 订阅 doh（全是境外节点、且会把选择重置成"关闭"）→ 内置列表优先，不改动用户所选
    old_doh = ('        if (infoJson.has("doh")) {' + chr(10) +
               '            String doh_json = infoJson.getAsJsonArray("doh").toString();' + chr(10) +
               '            if(!Hawk.get(HawkConfig.DOH_JSON, "").equals(doh_json)){' + chr(10) +
               '                Hawk.put(HawkConfig.DOH_URL, 0);' + chr(10) +
               '                Hawk.put(HawkConfig.DOH_JSON,doh_json);' + chr(10) +
               '            }' + chr(10) +
               '        }else {' + chr(10) +
               '            Hawk.put(HawkConfig.DOH_JSON,"");' + chr(10) +
               '        }')
    new_doh = ('        // 安全DNS以内置列表为准（腾讯/阿里 + Cloudflare/Google）；订阅 doh 不再覆盖、' + chr(10) +
               '        // 也不再把它重置成"关闭"' + chr(10) +
               '        if (!infoJson.has("doh")) {' + chr(10) +
               '            Hawk.put(HawkConfig.DOH_JSON,"");' + chr(10) +
               '        }')
    assert old_doh in h, '锚点丢失：doh 分支原文'
    h = h.replace(old_doh, new_doh, 1)

    write_text(ac, h)

    # (5) AdBlocker 增强：URL 关键字/正则、页面元素移除脚本
    ab_java = r"""package com.github.tvbox.osc.util;

import android.webkit.WebResourceResponse;

import com.orhanobut.hawk.Hawk;

import java.io.ByteArrayInputStream;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;

public class AdBlocker {

    // 广告域名（内置 + 订阅）
    private static final List<String> AD_HOSTS = new ArrayList<>();
    // 网页 URL 关键字
    private static final List<String> URL_KEYWORDS = new ArrayList<>();
    // 网页 URL 正则
    private static final List<Pattern> URL_REGEX = new ArrayList<>();
    // 播放页要摘掉的元素选择器
    private static final List<String> PAGE_SELECTORS = new ArrayList<>();
    // 播放页广告浮层文案关键词（娱乐城/博彩/体彩这类，按文字识别后摘掉）
    private static final List<String> PAGE_TEXT_KW = new ArrayList<>();

    public static void clear() {
        AD_HOSTS.clear();
        URL_KEYWORDS.clear();
        URL_REGEX.clear();
        PAGE_SELECTORS.clear();
        PAGE_TEXT_KW.clear();
    }

    public static boolean isEmpty() {
        return AD_HOSTS.isEmpty();
    }

    public static void addAdHost(String host) {
        if (host != null && !AD_HOSTS.contains(host)) AD_HOSTS.add(host);
    }

    public static boolean hasHost(String host) {
        return AD_HOSTS.contains(host);
    }

    public static void addUrlKeyword(String keyword) {
        if (keyword == null) return;
        String k = keyword.trim().toLowerCase();
        if (k.length() > 2 && !URL_KEYWORDS.contains(k)) URL_KEYWORDS.add(k);
    }

    public static void addUrlRegex(String regex) {
        if (regex == null) return;
        for (Pattern p : URL_REGEX) {
            if (p.pattern().equals(regex)) return;
        }
        try {
            URL_REGEX.add(Pattern.compile(regex));
        } catch (Throwable ignored) {
        }
    }

    public static void addPageSelector(String selector) {
        if (selector != null && selector.length() > 2 && !PAGE_SELECTORS.contains(selector)) PAGE_SELECTORS.add(selector);
    }

    public static void addPageTextKeyword(String keyword) {
        if (keyword == null) return;
        String k = keyword.trim();
        if (k.length() > 1 && !PAGE_TEXT_KW.contains(k)) PAGE_TEXT_KW.add(k);
    }

    private static String hostOf(String url) {
        String host = url;
        int scheme = host.indexOf("://");
        if (scheme > 0) host = host.substring(scheme + 3);
        int slash = host.indexOf('/');
        if (slash >= 0) host = host.substring(0, slash);
        int question = host.indexOf('?');
        if (question >= 0) host = host.substring(0, question);
        int colon = host.indexOf(':');
        if (colon >= 0) host = host.substring(0, colon);
        int at = host.indexOf('@');
        if (at >= 0) host = host.substring(at + 1);
        return host.toLowerCase();
    }

    // 总开关：设置页「去广告」= 开启时才生效，关闭则完全不过滤
    public static boolean enabled() {
        try {
            return Hawk.get(HawkConfig.M3U8_PURIFY, true);
        } catch (Throwable ignored) {
            return true;
        }
    }

    public static boolean isAd(String url) {
        if (!enabled()) return false;
        if (url == null) return false;
        String lower = url.toLowerCase();
        for (String adHost : AD_HOSTS) {
            if (lower.contains(adHost)) return true;
        }
        for (String keyword : URL_KEYWORDS) {
            if (lower.contains(keyword)) return true;
        }
        for (Pattern pattern : URL_REGEX) {
            try {
                if (pattern.matcher(lower).find()) return true;
            } catch (Throwable ignored) {
            }
        }
        return false;
    }

    // 播放页（WebView 解析类源）加载完后摘除广告元素
    public static String removeElementScript() {
        if (!enabled()) return "";
        if (PAGE_SELECTORS.isEmpty() && PAGE_TEXT_KW.isEmpty()) return "";
        StringBuilder sb = new StringBuilder();
        sb.append("(function(){try{var list=[");
        for (int i = 0; i < PAGE_SELECTORS.size(); i++) {
            if (i > 0) sb.append(",");
            sb.append('"').append(PAGE_SELECTORS.get(i).replace("\\", "\\\\").replace("\"", "\\\"")).append('"');
        }
        sb.append("];for(var i=0;i<list.length;i++){try{var els=document.querySelectorAll(list[i]);for(var j=0;j<els.length;j++){var el=els[j];if(el&&el.parentNode)el.parentNode.removeChild(el);}}catch(e){}}");
        sb.append("}catch(e){}})();");
        String textScript = buildTextKeywordScript();
        return sb.toString() + textScript;
    }

    // 按文字特征摘浮层：娱乐城/博彩/体彩/百家乐这类广告层，正常影视站不会这样写字
    private static String buildTextKeywordScript() {
        if (PAGE_TEXT_KW.isEmpty()) return "";
        StringBuilder sb = new StringBuilder();
        sb.append("(function(){try{var kw=[");
        for (int i = 0; i < PAGE_TEXT_KW.size(); i++) {
            if (i > 0) sb.append(",");
            sb.append('"').append(PAGE_TEXT_KW.get(i).replace("\\", "\\\\").replace("\"", "\\\"")).append('"');
        }
        sb.append("];var all=document.querySelectorAll('body *');");
        sb.append("for(var i=0;i<all.length;i++){var el=all[i];if(!el||!el.parentNode)continue;");
        sb.append("var t=(el.innerText||el.textContent||'').replace(/\\s+/g,'');if(t.length===0||t.length>40)continue;");
        sb.append("for(var j=0;j<kw.length;j++){if(t.indexOf(kw[j])>=0){var st=null;try{st=window.getComputedStyle(el);}catch(e){}");
        sb.append("var fixed=st&&(st.position==='fixed'||st.position==='absolute');");
        sb.append("var small=el.offsetWidth>0&&el.offsetHeight>0&&el.offsetHeight<400;");
        sb.append("if(fixed||small){if(el.parentNode)el.parentNode.removeChild(el);}break;}}}");
        sb.append("}catch(e){}})();");
        return sb.toString();
    }

    public static WebResourceResponse createEmptyResource() {
        return new WebResourceResponse("text/plain", "utf-8", new ByteArrayInputStream("".getBytes()));
    }

}
"""
    assert 'return AD_HOSTS.isEmpty();' in ab_java, 'AdBlocker.isEmpty 缺 return'
    assert 'public static boolean enabled()' in ab_java, 'AdBlocker.enabled 缺失'
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/AdBlocker.java'), ab_java)

    log('去广告/DNS：内置精简规则（无远程清单）+ 内置 DoH（不读订阅自定义字段）')



    msf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/ModelSettingFragment.java')
    mh = read_text(msf)
    a4 = 'import com.github.tvbox.osc.util.DanmuHelper;'
    assert a4 in mh, '锚点丢失：Fragment import'
    a5 = '        tvm3u8AdText.setText(Hawk.get(HawkConfig.M3U8_PURIFY, true) ? "开启" : "关闭");'
    assert a5 in mh, '锚点丢失：去广告文本初始化'
    # 开关点一下立刻生效：开 → 重新套用内置规则并加载缓存；关 → 全部过滤停用
    a6 = ('                tvm3u8AdText.setText(!is_purify ? "开启" : "关闭");')
    assert a6 in mh, '锚点丢失：去广告开关点击'
    a7 = ('                tvm3u8AdText.setText(!is_purify ? "开启" : "关闭");' + chr(10) +
          '                if (!is_purify) {' + chr(10) +
          '                    com.github.tvbox.osc.util.BuiltinAdRules.apply();' + chr(10) +
          '                }')
    mh = mh.replace(a6, a7, 1)
    write_text(msf, mh)
    log('设置页：去广告开关即时生效（无远程清单、无长按清缓存）')



    # M3u8：支持全局插片广告正则（来自内置规则）
    m3f = jp('app/src/main/java/com/github/tvbox/osc/util/M3u8.java')
    m3t = read_text(m3f)
    if 'GLOBAL_AD_REGEX' not in m3t:
        anchor_g = '    private static final int MAX_FRAME_RATE_AD_BLOCK_SIZE = 12;'
        assert anchor_g in m3t, '锚点丢失：M3u8 常量'
        m3t = m3t.replace(anchor_g, anchor_g + chr(10) +
            '    private static final java.util.List<String> GLOBAL_AD_REGEX = new java.util.ArrayList<>();' + chr(10) + chr(10) +
            '    public static void addGlobalRegex(String regex) {' + chr(10) +
            '        if (regex != null && regex.length() > 0 && !GLOBAL_AD_REGEX.contains(regex)) GLOBAL_AD_REGEX.add(regex);' + chr(10) +
            '    }', 1)
    old_ret = ('        return list;' + chr(10) + '    }' + chr(10) + chr(10) + '    private static String clean(String line, List<String> ads) {')
    assert old_ret in m3t, '锚点丢失：getRegex 返回'
    m3t = m3t.replace(old_ret,
        '        List<String> merged = new ArrayList<>(list);' + chr(10) +
        '        merged.addAll(GLOBAL_AD_REGEX);' + chr(10) +
        '        return merged;' + chr(10) + '    }' + chr(10) + chr(10) +
        '    private static String clean(String line, List<String> ads) {', 1)
    write_text(m3f, m3t)

    # ApiConfig：启动即套用内置规则（订阅刷新后也保持）
    ac2 = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    h2 = read_text(ac2)
    a6 = '    private void loadDefaultConfig() {'
    assert a6 in h2, '锚点丢失：loadDefaultConfig'
    if 'BuiltinAdRules' not in h2:
        h2 = h2.replace('import com.github.tvbox.osc.util.AdBlocker;',
                        'import com.github.tvbox.osc.util.AdBlocker;' + chr(10) + 'import com.github.tvbox.osc.util.BuiltinAdRules;', 1)
        h2 = h2.replace(a6, a6 + chr(10) + '        if (Hawk.get(HawkConfig.M3U8_PURIFY, true)) BuiltinAdRules.apply();', 1)
        h2 = h2.replace('            VideoParseRuler.clearRule();',
                        '            VideoParseRuler.clearRule();' + chr(10) + '            if (Hawk.get(HawkConfig.M3U8_PURIFY, true)) BuiltinAdRules.apply();', 1)
        # 开关关闭时整套 m3u8 规则（内置 + 订阅）都不加载：真关，不是摆设
        wrap_old = ('        if (infoJson.has("rules")) {' + chr(10) +
                    '            VideoParseRuler.clearRule();' + chr(10) +
                    '            if (Hawk.get(HawkConfig.M3U8_PURIFY, true)) BuiltinAdRules.apply();')
        wrap_new = ('        if (Hawk.get(HawkConfig.M3U8_PURIFY, true)) {' + chr(10) +
                    '            if (infoJson.has("rules")) {' + chr(10) +
                    '            VideoParseRuler.clearRule();')
        assert wrap_old in h2, '锚点丢失：rules 块开头'
        h2 = h2.replace(wrap_old, wrap_new, 1)
        close_old = ('            }' + chr(10) + '        }' + chr(10) + chr(10) + '        // 安全DNS以内置列表为准')
        close_new = ('            }' + chr(10) + '        }' + chr(10) +
                     '            if (!infoJson.has("rules")) VideoParseRuler.clearRule();' + chr(10) +                     '            BuiltinAdRules.apply();' + chr(10) + '        }' + chr(10) + chr(10) +
                     '        // 安全DNS以内置列表为准')
        assert close_old in h2, '锚点丢失：rules 块收尾'
        h2 = h2.replace(close_old, close_new, 1)
        write_text(ac2, h2)

    # 线路菜单里的「推送」保持上游原样，不再改名

    # 投屏按钮：底座用 SDK>=30 才显示，很多电视是 SDK 28/29，按钮直接被藏了
    gate = ('        if (Build.VERSION.SDK_INT < 30) {' + '\n'
            + '            mCastBtn.setVisibility(GONE);' + '\n'
            + '        } else {' + '\n'
            + '            mCastBtn.setVisibility(VISIBLE);' + '\n'
            + '        }')
    if gate in t:
        t = t.replace(gate, '        mCastBtn.setVisibility(VISIBLE);', 1)
        # 横竖屏切换复位处还有一次同样的门槛判定，一起放行
        n2 = t.count('mCastBtn.setVisibility(Build.VERSION.SDK_INT < 30 ? GONE : VISIBLE);')
        t = t.replace('mCastBtn.setVisibility(Build.VERSION.SDK_INT < 30 ? GONE : VISIBLE);',
                      'mCastBtn.setVisibility(VISIBLE);')
        log('推送按钮：去掉 %d 处系统版本门槛，任何电视都常显' % (n2 + 1))
    else:
        fail('锚点丢失：投屏按钮的系统版本判定')

    # 播放器/解码切换：replay 后控件标签可能被刷回旧值 → 延迟补刷一次
    for o, n in (
        ('listener.setAllowSwitchPlayer(false);',
         'listener.setAllowSwitchPlayer(false);' + NL + '                    tkRefreshCfgView();'),
        ('                    listener.replay(false);' + NL
         + '                    hideBottom();' + NL
         + '                } catch (JSONException e) {',
         '                    listener.replay(false);' + NL
         + '                    tkRefreshCfgView();' + NL
         + '                    hideBottom();' + NL
         + '                } catch (JSONException e) {'),
    ):
        if o not in t:
            fail('锚点丢失：切换后刷新 ' + o[:40])
        t = t.replace(o, n)

    log('播放器/解码切换后延迟补刷标签')

    # 自适应 UI
    if 'tkAdaptiveUi' in t:
        fail('tkAdaptiveUi 已存在，拒绝重复注入')
    t = t.replace('    private String getPlayerShortName(int playerType) {',
                  TK_ADAPTIVE + '    private String getPlayerShortName(int playerType) {', 1)
    a6 = ('    public void setPlayerConfig(JSONObject playerCfg) {' + NL
          + '        this.mPlayerConfig = playerCfg;' + NL
          + '        updatePlayerCfgView();' + NL
          + '    }')
    if a6 not in t:
        fail('锚点丢失：setPlayerConfig')
    t = t.replace(a6, a6[:-1] + '    tkAdaptiveUi();' + NL + '    }', 1)
    a7 = ('        super.onSizeChanged(w, h, oldw, oldh);' + NL
          + '        initLandscapePortraitBtnInfo();' + NL
          + '    }')
    if a7 not in t:
        fail('锚点丢失：onSizeChanged')
    t = t.replace(a7, a7.replace('        initLandscapePortraitBtnInfo();' + NL,
                                 '        initLandscapePortraitBtnInfo();' + NL + '        tkAdaptiveUi();' + NL), 1)
    log('自适应：按屏宽/电视判定调整时间字号、底栏边距、按钮间距')

    write_text(jp(VOD), t)
    log('VodController：片头时间入上格、搜弹幕/视轨物理摘除（+1.5s/5s 复扫）')

    p = jp(PLAYER_HELPER)
    if os.path.isfile(p):
        h = read_text(p)
        for old, new in SHORT_NAMES:
            h = h.replace(old, new)
        write_text(p, h)
        log('播放器名称缩短：IJK / EXO / MX / Reex / Kodi / VLC')

    ph = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    if os.path.isfile(ph):
        pt = read_text(ph)
        if 'removeElementScript' not in pt:
            a_p = '    public void onPageFinished(WebView view, String url) {'
            if a_p in pt:
                pt = pt.replace(a_p, a_p + chr(10) +
                    '        try {' + chr(10) +
                    '            String adScript = com.github.tvbox.osc.util.AdBlocker.removeElementScript();' + chr(10) +
                    '            if (adScript.length() > 0) view.evaluateJavascript(adScript, null);' + chr(10) +
                    '        } catch (Throwable ignored) {' + chr(10) +
                    '        }', 1)
                write_text(ph, pt)

    emit_builtin()
    emit_adrules()
    lint_java_literals()

    # 防再犯：括号配平检查（曾出现 formatHMS(position))); 多一个右括号）
    vc = read_text(jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java'))
    for line in vc.split(chr(10)):
        if '));' in line and 'setText(' in line and line.count(')') > line.count('('):
            fail('括号不配平：' + line.strip())

    # 防再犯：跨包调用必须带 import
    acx = read_text(jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java'))
    if 'BuiltinAdRules.apply()' in acx and 'import com.github.tvbox.osc.util.BuiltinAdRules;' not in acx:
        fail('ApiConfig 缺少 BuiltinAdRules 的 import')
    log('内置规则固化：广告域名/源级正则/网页规则/插片正则全部编译进包')


# ---------------------------------------------------------------- 自检

def apply_top_width():
    """上游右上容器只占 1/4 屏宽：网速 + 播放时间 + 系统时间三串字排一行必然挤在一起。
    只调整宽度分配（左 2 : 右 3），显隐逻辑完全不动，保持上游 1002/1003 原样。"""
    ET.register_namespace('android', NS)
    path = jp(LAYOUT)
    tree = ET.parse(path)
    root = tree.getroot()
    l = find_id(root, 'tv_top_l_container')
    r = find_id(root, 'tv_top_r_container')
    sd = find_id(root, 'tv_screen_display')
    if l is None or r is None or sd is None:
        fail('顶部宽度锚点丢失')
    if r.get(A + 'layout_weight') == '3':
        log('  = 顶部右栏宽度已是 3，跳过')
        return
    l.set(A + 'layout_weight', '2')
    r.set(A + 'layout_weight', '3')
    # 让时间行占满右栏再靠右对齐，否则 wrap_content 超宽时从左边溢出盖住片名
    sd.set(A + 'layout_width', 'match_parent')
    tree.write(path, encoding='utf-8', xml_declaration=True)
    log('顶部：右栏宽度 1 -> 3（网速与时间不再叠字），左栏 3 -> 2')


def apply_fast_start():
    """起播流程完全回上游：不插字段、不插方法、不改 playM3u8。
    这里刻意留成空步骤，只为保持 main() 里的步骤顺序不变（下游有拿它当锚点的历史）。
    """
    log('起播放行：完全回上游（0 改动属正常）')

def apply_download():
    """下载链路：底栏不放按钮（入口统一在详情页，U47 定稿），这里只负责删掉历史遗留的底栏下载按钮、
    补 WAKE_LOCK 保活、写入 TkDownloader（m3u8 拼 ts / mp4 走系统下载器）。"""
    L = chr(10)
    ET.register_namespace('android', NS)
    path = jp(LAYOUT)
    tree = ET.parse(path)
    root = tree.getroot()
    # 底栏不再放「下载」按钮：下载入口统一走详情页（U47 定稿）
    dl_old = find_id(root, 'play_download')
    if dl_old is not None:
        parents(root)[dl_old].remove(dl_old)
        tree.write(path, encoding='utf-8', xml_declaration=True)
        log('底栏下载按钮：已移除（下载入口只留详情页）')
    else:
        log('底栏不放下载按钮（入口在详情页）')

    # 下载保活：分片流一息屏就断，必须 WAKE_LOCK 才能扛住整集几十 MB
    mf = jp('app/src/main/AndroidManifest.xml')
    m = read_text(mf)
    if 'android.permission.WAKE_LOCK' not in m:
        fst = 'android:name="android.permission.FOREGROUND_SERVICE"'
        if fst not in m:
            fail('manifest 锚点丢失：FOREGROUND_SERVICE')
        m = re.sub(r'(<uses-permission[^>]*' + re.escape(fst) + r'[^>]*/>)',
                   r'\1' + L + '    <uses-permission android:name="android.permission.WAKE_LOCK" />',
                   m, count=1)
        if 'android.permission.WAKE_LOCK' not in m:
            fail('WAKE_LOCK 权限没写进 manifest')
        write_text(mf, m)

    # 下载位置档位常量（0=影片 1=下载）；已存在则不重复加
    hc = jp('app/src/main/java/com/github/tvbox/osc/util/HawkConfig.java')
    hct = read_text(hc)
    if 'DOWNLOAD_DIR' not in hct:
        anchor = '    public static boolean hotVodDelete;'
        if anchor not in hct:
            fail('HawkConfig 锚点丢失：hotVodDelete', 'apply_download')
        hct = hct.replace(anchor,
                          '    public static final String DOWNLOAD_DIR = "download_dir";' + L + anchor, 1)
        write_text(hc, hct)

    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloader.java'), TK_DL_JAVA)

    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    txt = read_text(pf)
    if 'TkDownloader.lastUrl' not in txt:
        a = '        final String finalUrl = url;'
        if a not in txt:
            fail('下载锚点丢失：PlayFragment 的 finalUrl')
        b = (a + L
             + '        try {' + L
             + '            com.github.tvbox.osc.util.TkDownloader.lastUrl = finalUrl;' + L
             + '            String tkName = mVodInfo == null ? "" : mVodInfo.name;' + L
             + '            VodInfo.VodSeries tkSeries = mVodInfo == null ? null : getCurrentSeries(mVodInfo.playFlag, mVodInfo.playIndex);' + L
             + '            com.github.tvbox.osc.util.TkDownloader.lastTitle = tkSeries == null ? tkName : (tkName + "_" + tkSeries.name);' + L
             + '        } catch (Throwable ignored) {}')
        txt = txt.replace(a, b, 1)
    if 'mController.tkHost = this;' not in txt:
        a = '        mController = new VodController(requireContext());'
        if a not in txt:
            fail('下载锚点丢失：mController 创建')
        txt = txt.replace(a, a + L + '        mController.tkHost = this;', 1)
    if 'tkShowDownloadDialog()' not in txt:
        a = '    public void playNext(boolean isProgress) {'
        if a not in txt:
            fail('下载锚点丢失：PlayFragment playNext')
        txt = txt.replace(a, TK_DL_DIALOG.strip(L) + L + a, 1)
    write_text(pf, txt)

    vc_path = jp(VOD)
    vc = read_text(vc_path)
    # 底栏没有下载按钮了，只需要留着 tkHost 这个挂点（PlayFragment 会赋值）
    if 'public Object tkHost' not in vc:
        a = '    TextView mCastBtn;'
        if a not in vc:
            fail('下载锚点丢失：mCastBtn 字段')
        vc = vc.replace(a, a + L + '    public Object tkHost = null;', 1)
    # 老版本残留的下载按钮字段/绑定/点击块，一并清掉（否则 R.id.play_download 不存在）
    k = vc.find('        if (mTkDownloadBtn != null) {')
    if k >= 0:
        e = vc.find(L + '        }' + L, k)
        if e > k:
            vc = vc[:k] + vc[e + len(L + '        }' + L):]
    for dead in ('        mTkDownloadBtn = findViewById(R.id.play_download);' + L,
                 '    TextView mTkDownloadBtn;' + L):
        vc = vc.replace(dead, '', 1)
    write_text(vc_path, vc)

    if find_id(ET.parse(jp(LAYOUT)).getroot(), 'play_download') is not None:
        fail('底栏下载按钮没删干净')
    dl = read_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloader.java'))
    for key in ('public static void enqueue', 'loopWorker', 'downloadM3u8', 'downloadMp4', 'AES/CBC',
                'getBytesRetry', 'wlOn', 'wlOff'):
        if key not in dl:
            fail('TkDownloader 生成异常：缺 ' + key)
    pfx = read_text(pf)
    for key in ('TkDownloader.lastUrl', 'mController.tkHost = this;', 'tkShowDownloadDialog()'):
        if key not in pfx:
            fail('PlayFragment 缺 ' + key)
    vcx = read_text(vc_path)
    for key in ('tkHost',):
        if key not in vcx:
            fail('VodController 缺 ' + key)
    log('下载：点按钮弹选集框（可多选）→ 串行排队；m3u8 拼 ts / mp4 走系统下载器，目录在设置页可选（影片/下载），退出即停')


def apply_download_dir():
    """设置页加「下载位置」一行：预设目录切换（影片/tvbox 默认、下载/tvbox）。依附 OPT_DOWNLOAD。"""
    L = chr(10)
    ET.register_namespace('android', NS)

    # ---- ① 布局：在「关于」所在行前面插一整行，内含一个条目 ----
    xml = jp('app/src/main/res/layout/fragment_model.xml')
    tree = ET.parse(xml)
    root = tree.getroot()
    if find_id(root, 'llDownloadDir') is None:
        about = find_id(root, 'llAbout')
        if about is None:
            fail('设置页布局锚点丢失：llAbout', 'apply_download_dir')
        pars = parents(root)
        about_row = pars[about]          # 数据备份/关于 那个水平行
        root_v = pars[about_row]         # 外层垂直容器

        item = ET.Element('LinearLayout')
        item.set(A + 'id', '@+id/llDownloadDir')
        item.set(A + 'layout_width', '@dimen/vs_0')
        item.set(A + 'layout_height', 'match_parent')
        item.set(A + 'layout_weight', '1')
        item.set(A + 'background', '@drawable/shape_setting_model_focus')
        item.set(A + 'focusable', 'true')
        item.set(A + 'gravity', 'center_vertical')
        item.set(A + 'orientation', 'horizontal')
        item.set(A + 'paddingLeft', '@dimen/vs_20')
        item.set(A + 'paddingRight', '@dimen/vs_20')

        title = ET.SubElement(item, 'TextView')
        title.set(A + 'layout_width', 'wrap_content')
        title.set(A + 'layout_height', 'wrap_content')
        title.set(A + 'text', '下载位置')
        title.set(A + 'textColor', '@android:color/white')
        title.set(A + 'textSize', '@dimen/ts_24')

        space = ET.SubElement(item, 'Space')
        space.set(A + 'layout_width', '0dp')
        space.set(A + 'layout_height', 'wrap_content')
        space.set(A + 'layout_weight', '1')

        val = ET.SubElement(item, 'TextView')
        val.set(A + 'id', '@+id/tvDownloadDir')
        val.set(A + 'layout_width', 'wrap_content')
        val.set(A + 'layout_height', 'wrap_content')
        val.set(A + 'textColor', '@android:color/white')
        val.set(A + 'textSize', '@dimen/ts_24')

        arrow = ET.SubElement(item, 'TextView')
        arrow.set(A + 'layout_width', 'wrap_content')
        arrow.set(A + 'layout_height', 'wrap_content')
        arrow.set(A + 'layout_marginStart', '@dimen/vs_10')
        arrow.set(A + 'layout_marginLeft', '@dimen/vs_10')
        arrow.set(A + 'text', '>')
        arrow.set(A + 'textColor', '@android:color/white')
        arrow.set(A + 'textSize', '@dimen/ts_30')

        row = ET.Element('LinearLayout')
        row.set(A + 'layout_width', '@dimen/vs_0')
        row.set(A + 'layout_height', '@dimen/vs_60')
        row.set(A + 'layout_weight', '1')
        row.set(A + 'layout_marginStart', '@dimen/vs_5')
        row.set(A + 'layout_marginLeft', '@dimen/vs_5')
        row.set(A + 'layout_marginBottom', '@dimen/vs_10')
        row.set(A + 'focusable', 'false')
        row.set(A + 'orientation', 'horizontal')
        row.append(item)

        idx = list(root_v).index(about_row)
        root_v.insert(idx, row)
        tree.write(xml, encoding='utf-8', xml_declaration=True)
        log('设置页新增「下载位置」一行（影片 / 下载 预设切换）')

    # ---- ② 绑定：字段、初始化文字、点击弹选择框 ----
    mf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/ModelSettingFragment.java')
    t = read_text(mf)

    if 'tvDownloadDir' not in t:
        a = '    private TextView tvDns;'
        if a not in t:
            fail('设置页 Fragment 锚点丢失：tvDns 字段', 'apply_download_dir')
        t = t.replace(a, a + L + '    private TextView tvDownloadDir;', 1)

        a = '        tvDns = findViewById(R.id.tvDns);'
        if a not in t:
            fail('设置页 Fragment 锚点丢失：tvDns findViewById', 'apply_download_dir')
        t = t.replace(a, a + L
                       + '        tvDownloadDir = findViewById(R.id.tvDownloadDir);' + L
                       + '        tvDownloadDir.setText((Hawk.get(HawkConfig.DOWNLOAD_DIR, 0) == 1) ? "下载 / tvbox" : "影片 / tvbox");', 1)

        block = (
            '        findViewById(R.id.llDownloadDir).setOnClickListener(new View.OnClickListener() {' + L +
            '            @Override' + L +
            '            public void onClick(View v) {' + L +
            '                FastClickCheckUtil.check(v);' + L +
            '                int dir = Hawk.get(HawkConfig.DOWNLOAD_DIR, 0);' + L +
            '                final String[] dirs = new String[]{"影片 / tvbox", "下载 / tvbox"};' + L +
            '                SelectDialog<String> dialog = new SelectDialog<>(mActivity);' + L +
            '                dialog.setTip("请选择下载位置");' + L +
            '                dialog.setAdapter(new SelectDialogAdapter.SelectDialogInterface<String>() {' + L +
            '                    @Override' + L +
            '                    public void click(String value, int pos) {' + L +
            '                        tvDownloadDir.setText(dirs[pos]);' + L +
            '                        Hawk.put(HawkConfig.DOWNLOAD_DIR, pos);' + L +
            '                        com.github.tvbox.osc.util.TkDownloader.refreshBucket();' + L +
            '                    }' + L +
            '                    @Override' + L +
            '                    public String getDisplay(String val) {' + L +
            '                        return val;' + L +
            '                    }' + L +
            '                }, new DiffUtil.ItemCallback<String>() {' + L +
            '                    @Override' + L +
            '                    public boolean areItemsTheSame(@NonNull @NotNull String oldItem, @NonNull @NotNull String newItem) {' + L +
            '                        return oldItem.equals(newItem);' + L +
            '                    }' + L +
            '                    @Override' + L +
            '                    public boolean areContentsTheSame(@NonNull @NotNull String oldItem, @NonNull @NotNull String newItem) {' + L +
            '                        return oldItem.equals(newItem);' + L +
            '                    }' + L +
            '                }, java.util.Arrays.asList(dirs), dir);' + L +
            '                dialog.show();' + L +
            '            }' + L +
            '        });' + L)

        a = '        findViewById(R.id.llApi).setOnClickListener(new View.OnClickListener() {'
        if a not in t:
            fail('设置页 Fragment 锚点丢失：llApi 点击块', 'apply_download_dir')
        t = t.replace(a, block + a, 1)
        write_text(mf, t)
        log('下载位置：设置项已绑定（切换后即时生效，新任务落到所选目录）')

    # ---- ③ 自检关键字 ----
    hc = read_text(jp('app/src/main/java/com/github/tvbox/osc/util/HawkConfig.java'))
    if 'DOWNLOAD_DIR' not in hc:
        fail('HawkConfig 缺 DOWNLOAD_DIR 常量', 'apply_download_dir')
    dl = read_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloader.java'))
    for kw in ('refreshBucket()', 'bucketEnv()', 'relPath()', 'DIRECTORY_DOWNLOADS'):
        if kw not in dl:
            fail('TkDownloader 缺下载位置逻辑：' + kw, 'apply_download_dir')


def apply_search_boost():
    """搜索结果偏少：源清单不自动增补、每批只 6 个源、单源 15s 超时、searchable=0 的源被排除、带书名号就搜不到。"""
    L = chr(10)

    # ① 源池：只让真正支持搜索的源排队。searchable=0 的源搜不出结果，
    #    却会占满每批的并发名额、各自拖到 18 秒超时 —— 表现就是"全都搜不到东西"。
    p = jp('app/src/main/java/com/github/tvbox/osc/util/SearchHelper.java')
    s = read_text(p)
    if 'tk不限 searchable' in s:
        s = s.replace('            // tk不限 searchable：不支持搜索的源也排一遍，失败按普通超时处理' + L,
                      '            if (!bean.isSearchable()) {' + L +
                      '                continue;' + L +
                      '            }' + L, 1)
        write_text(p, s)

    # ③ 并发与超时：每批 6 个 -> 10 个；批次推进 3s/2s -> 1s；单源 15s -> 18s
    for rel, pump in (('app/src/main/java/com/github/tvbox/osc/ui/activity/FastSearchActivity.java', True),
                      ('app/src/main/java/com/github/tvbox/osc/ui/activity/SearchActivity.java', False)):
        t = read_text(jp(rel))
        t = t.replace('private static final int SEARCH_THREAD_COUNT = 6;',
                      'private static final int SEARCH_THREAD_COUNT = 10;', 1)
        t = t.replace('private static final int SEARCH_NEXT_BATCH_SECONDS = 3;',
                      'private static final int SEARCH_NEXT_BATCH_SECONDS = 1;', 1)
        t = t.replace('private static final int SEARCH_SITE_TIMEOUT_SECONDS = 15;',
                      'private static final int SEARCH_SITE_TIMEOUT_SECONDS = 18;', 1)
        if pump:
            t = t.replace('private static final int SEARCH_PUMP_SECONDS = 2;',
                          'private static final int SEARCH_PUMP_SECONDS = 1;', 1)
        write_text(jp(rel), t)

    # ④ 关键词归一：《》 引号 空格 先去掉，不然源那边对不上
    clean = ('        if (title != null) {' + L +
             '            // tk关键词归一：去掉书名号和引号，源那边才匹配得上' + L +
             '            title = title.replace("《", "").replace("》", "")' + L +
             '                    .replace("“", "").replace("”", "").replace(String.valueOf((char) 34), "")' + L +
             '                    .trim();' + L +
             '        }')
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/FastSearchActivity.java')
    t = read_text(pf)
    if 'tk关键词归一' not in t:
        a3 = '        this.searchTitle = title;'
        if a3 not in t:
            fail('搜索增强锚点丢失：FastSearchActivity 的 searchTitle')
        t = t.replace(a3, clean + L + '        this.searchTitle = title;', 1)
        write_text(pf, t)
    ps = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/SearchActivity.java')
    t = read_text(ps)
    if 'tk关键词归一' not in t:
        a4 = '        etSearch.setText(title);'
        if a4 not in t:
            fail('搜索增强锚点丢失：SearchActivity 的 etSearch')
        t = t.replace(a4, clean + L + '        etSearch.setText(title);', 1)
        write_text(ps, t)

    # ⑤ 校验
    h = read_text(jp('app/src/main/java/com/github/tvbox/osc/util/SearchHelper.java'))
    if 'if (!bean.isSearchable()) {' not in h:
        fail('搜索增强没写进 SearchHelper')
    for rel in ('app/src/main/java/com/github/tvbox/osc/ui/activity/FastSearchActivity.java',
                'app/src/main/java/com/github/tvbox/osc/ui/activity/SearchActivity.java'):
        t = read_text(jp(rel))
        for key in ('SEARCH_THREAD_COUNT = 10;', 'SEARCH_NEXT_BATCH_SECONDS = 1;',
                    'SEARCH_SITE_TIMEOUT_SECONDS = 18;', 'tk关键词归一'):
            if key not in t:
                fail('搜索增强缺 ' + key + ' @ ' + rel)
    log('搜索：源池不缩（不限 searchable）+ 每批 10 个源 + 1s 推进 + 单源 18s + 关键词去书名号；勾选不自动补源')


def apply_btn_whitelist():
    """底栏只允许我方按钮存在：运行时被塞进来的（如 Zx推送）第一时间删掉，不再"先显示后消失"。"""
    L = chr(10)
    ok = ['play_label', 'play_pre', 'play_next', 'play_retry', 'play_refresh', 'play_scale',
          'play_speed', 'play_player', 'play_ijk', 'play_time_start_end_text',
          'tk_slot_start', 'play_time_start', 'tk_slot_end', 'play_time_end', 'play_time_reset',
          'play_cast', 'zimu_select', 'audio_track_select', 'video_track_select',
          'danmu_setting', 'landscape_portrait', 'screen_display', 'play_more']
    arr = ', '.join('"%s"' % k for k in ok)
    method = L.join([
        '    private static final String[] TK_BTN_OK = {%s};' % arr,
        '',
        '    // 白名单：底栏只留我方按钮；运行时被塞进来的（含 Zx推送 这类）当场删掉',
        '    private void tkPurgeButtons() {',
        '        try {',
        '            android.view.ViewGroup g = findViewById(R.id.play_btn_group);',
        '            if (g == null) return;',
        '            for (int i = g.getChildCount() - 1; i >= 0; i--) {',
        '                android.view.View c = g.getChildAt(i);',
        '                String idn = "";',
        '                try {',
        '                    if (c.getId() != android.view.View.NO_ID) {',
        '                        idn = getResources().getResourceEntryName(c.getId());',
        '                    }',
        '                } catch (Throwable ignored) {',
        '                }',
        '                if (idn.length() > 0) {',
        '                    boolean keep = false;',
        '                    for (String w : TK_BTN_OK) {',
        '                        if (w.equals(idn)) { keep = true; break; }',
        '                    }',
        '                    if (!keep) g.removeView(c);',
        '                    continue;',
        '                }',
        '                if (c.findViewById(R.id.tk_slot_start) != null || c.findViewById(R.id.tk_slot_end) != null) continue;',
        '                g.removeView(c);',
        '            }',
        '        } catch (Throwable ignored) {',
        '        }',
        '    }',
        '    // 延迟再清三次：源常在进页面几百毫秒后才把按钮塞进来',
        '    private void tkPurgeLater() {',
        '        try {',
        '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {',
        '                public void run() { tkPurgeButtons(); tkPurgeTextAll(); }',
        '            }, 600);',
        '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {',
        '                public void run() { tkPurgeButtons(); tkPurgeTextAll(); }',
        '            }, 2000);',
        '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {',
        '                public void run() { tkPurgeButtons(); tkPurgeTextAll(); }',
        '            }, 5000);',
        '        } catch (Throwable ignored) {',
        '        }',
        '    }',
        '    // 纯文字、无图标的“推送”类按钮 = 外来注入；我方推送带 v_cast 图标，不会被误删',
        '    private void tkPurgeTextAll() {',
        '        try {',
        '            android.view.ViewGroup root = findViewById(R.id.bottom_container);',
        '            if (root != null) tkPurgeText(root);',
        '        } catch (Throwable ignored) {',
        '        }',
        '    }',
        '    private void tkPurgeText(android.view.View v) {',
        '        if (!(v instanceof android.view.ViewGroup)) return;',
        '        android.view.ViewGroup g = (android.view.ViewGroup) v;',
        '        for (int i = g.getChildCount() - 1; i >= 0; i--) {',
        '            android.view.View c = g.getChildAt(i);',
        '            if (c instanceof android.widget.TextView) {',
        '                android.widget.TextView tv = (android.widget.TextView) c;',
        '                CharSequence cs = tv.getText();',
        '                String s = cs == null ? "" : cs.toString();',
        '                if (s.contains("推送") || s.indexOf("x推送") >= 0 || s.indexOf("X推送") >= 0) {',
        '                    android.graphics.drawable.Drawable[] ds = tv.getCompoundDrawables();',
        '                    boolean hasIcon = false;',
        '                    for (android.graphics.drawable.Drawable d : ds) { if (d != null) { hasIcon = true; break; } }',
        '                    if (!hasIcon) { g.removeView(c); continue; }',
        '                }',
        '            }',
        '            tkPurgeText(c);',
        '        }',
        '    }'])
    vp = jp(VOD)
    vc = read_text(vp)
    a = '    private JSONObject mPlayerConfig = null;'
    if vc.count(a) != 1:
        fail('白名单锚点丢失：mPlayerConfig')
    TK_HEAL = '''
    // 底栏按钮行的横滑位置：控制栏每次显隐都会让内容宽度变化，
    // HorizontalScrollView 会把 scrollX 夹回去，看着就像按钮自己左右挪了一下。

    private int tkScrollX = 0;
    private void tkKeepScroll() {
        try {
            View g = findViewById(R.id.play_btn_group);
            if (g == null || g.getParent() == null) return;
            if (!(g.getParent() instanceof android.widget.HorizontalScrollView)) return;
            final android.widget.HorizontalScrollView h = (android.widget.HorizontalScrollView) g.getParent();
            final int target = tkScrollX;
            // 等这一帧布局完成（显隐刚改完宽高还是旧的），再把横滑位置按回去
            h.post(new Runnable() {
                public void run() {
                    try {
                        if (h.getChildCount() == 0) return;
                        int max = Math.max(0, h.getChildAt(0).getWidth() - h.getWidth());
                        h.scrollTo(Math.min(target, max), 0);
                        tkScrollX = h.getScrollX();
                    } catch (Throwable ignored) {
                    }
                }
            });
        } catch (Throwable ignored) {
        }
    }

    // 底栏自愈：只在「展开控制栏」这一个时机清一次，不挂常驻轮询。
    // 原先 900ms 一轮是防第三方往按钮行塞东西/把透明度清零，
    // 但这类事只会发生在控制栏展示期间，展开时清一遍就够，没必要一直盯着。
    private void tkSelfHeal() {
        try {
            if (!isAttachedToWindow()) return;
            android.view.ViewGroup b = findViewById(R.id.bottom_container);
            android.view.ViewGroup g = findViewById(R.id.play_btn_group);
            if (b == null || g == null) return;
            if (b.getVisibility() != android.view.View.VISIBLE) return;
            if (g.getVisibility() != android.view.View.VISIBLE) g.setVisibility(android.view.View.VISIBLE);
            if (g.getAlpha() < 0.99f) g.setAlpha(1.0f);
            // 只恢复透明度，绝不改子项可见性：竖屏/按场景本来该隐藏的按钮（片头尾/投屏/字幕…）
            // 一旦被拉出来，按钮行宽度就会跳变，HorizontalScrollView 跟着重排，
            // 实机表现就是"点屏幕中间，图标左右闪一下"。
            for (int i = 0; i < g.getChildCount(); i++) {
                android.view.View c = g.getChildAt(i);
                if (c.getVisibility() == android.view.View.VISIBLE && c.getAlpha() <= 0.05f) {
                    c.setAlpha(1.0f);
                }
            }
            tkKeepScroll();
        } catch (Throwable ignored) {
        }
    }

    private void tkStopHeal() {
    }
'''
    if 'TK_BTN_OK' not in vc:
        vc = vc.replace(a, a + L + method + L + TK_HEAL, 1)
    # 底栏每次弹出都清一遍（源会在显示时把 zx推送 这类塞进按钮行）
    sb = ('    void showBottom() {' + L
          + '        mHandler.removeMessages(1003);' + L
          + '        mHandler.sendEmptyMessage(1002);' + L
          + '        mNextBtn.requestFocus();' + L
          + '    }')
    sb2 = ('    void showBottom() {' + L
           + '        mHandler.removeMessages(1003);' + L
           + '        mHandler.sendEmptyMessage(1002);' + L
           + '        mNextBtn.requestFocus();' + L
           + '        tkPurgeButtons();' + L
           + '        tkPurgeTextAll();' + L
           + '        tkPurgeLater();' + L
           + '        tkKeepScroll();' + L
           + '        tkSelfHeal();' + L
           + '    }')
    if sb2 not in vc:
        if sb not in vc:
            fail('白名单锚点丢失：showBottom')
        vc = vc.replace(sb, sb2, 1)

    old = ('    private void tkAdaptiveUi() {' + L +
           '        // tk：尺寸已全部静态化到 dimen（按屏宽/方向自动生效），不再运行时重排' + L +
           '    }')
    # 只留横滑复位：按钮清理与自愈在 showBottom（每次底栏弹出）已经做，这里再跑一遍是重复劳动
    new = L.join(['    private void tkAdaptiveUi() {',
                  '        // tk：尺寸已全部静态化到 dimen（按屏宽/方向自动生效），不再运行时重排；',
                  '        //     这里只补一次横滑位置（起播/旋屏时内容宽度会变）',
                  '        tkKeepScroll();',
                  '    }'])
    if old in vc:
        vc = vc.replace(old, new, 1)
    elif 'tkPurgeButtons();' not in vc:
        fail('tkAdaptiveUi 锚点丢失')
    # 自愈链的生命周期：View 一脱离窗口就移除回调，绝不在后台留一条 900ms 的循环
    od = '        mHandler.removeCallbacks(myRunnable2);'
    if 'tkStopHeal();' not in vc:
        if od not in vc:
            fail('自愈清理锚点丢失：onDetachedFromWindow')
        vc = vc.replace(od, od + L + '        tkStopHeal();', 1)
    write_text(vp, vc)
    vcx = read_text(vp)
    if 'tkKeepScroll' not in vcx:
        fail('横滑保持 没写入')
    for kw in ('"play_time_start",', '"play_time_end",'):
        if kw not in vcx:
            fail('底栏白名单漏了片头/片尾：' + kw)
    if 'TK_BTN_OK' not in vcx or 'tkPurgeButtons();' not in vcx or 'tkSelfHeal();' not in vcx:
        fail('白名单没写入')
    log('底栏白名单：只保留 %d 个我方按钮，运行时塞进来的（Zx推送等）当场删除' % len(ok))


def apply_speed_fix():
    """1) 净化结果复用：切软解/硬解/换播放器都会重走 playM3u8，原来每次都干等 3.5 秒拉清单；
       同一地址已经净化过就直接走代理起播，秒切。
       2) seekBar 高度原本写死 30mm（手机约 66dp，把底栏顶得很高、进度条看着悬在中间），
       改成按屏型分级的静态 dp，底栏收回来贴底。"""
    L = chr(10)
    vp = jp(VOD)
    vc = read_text(vp)
    lay = jp(LAYOUT)
    xt = read_text(lay)
    acted = []

    # ---- 2) seekBar 高度静态化 ----
    if 'tk_seek_h' not in xt:
        key = 'android:id="@+id/seekBar"'
        if xt.count(key) != 1:
            fail('seekBar 锚点丢失')
        i = xt.find(key)
        old = 'android:layout_height="@dimen/vs_30"'
        j = xt.find(old, i)
        if j < 0 or j - i > 700:
            fail('seekBar 高度锚点丢失')
        xt = xt[:j] + 'android:layout_height="@dimen/tk_seek_h"' + xt[j + len(old):]
        write_text(lay, xt)
        acted.append('seekBar 高度：30mm → @dimen/tk_seek_h')

    dims = {'values': '16dp', 'values-port': '14dp', 'values-sw720dp': '20dp'}
    for d in dims:
        p = jp('app/src/main/res', d, 'tk_dimens.xml')
        if not os.path.exists(p):
            fail('tk_dimens.xml 缺失：' + d)

    for d in dims:
        p = jp('app/src/main/res', d, 'tk_dimens.xml')
        s = read_text(p)
        if 'tk_seek_h' in s:
            continue
        v = dims[d]
        s = s.replace('</resources>', '<dimen name="tk_seek_h">%s</dimen>' % v + L + '</resources>', 1)
        write_text(p, s)

    for x in acted:
        log(x)
    log('底栏进度条行高：手机 16dp / 竖屏 14dp / 电视 20dp（静态，不再受 30mm 影响）')


def apply_static_ui():
    """把底栏边距/时间字号/按钮间距全部静态化到 dimen（按屏宽与方向自动生效），
    干掉运行时 tkAdaptiveUi 重排 —— 消除"先小字后大字"的跳变与重复 requestLayout。"""
    L = chr(10)
    res = jp('app/src/main/res')
    # 幂等：间距已经全换成 tk_btn_gap、且找不到旧的 vs_5 锚点，说明这一趟已经做过了。
    # 不跳过的话第二次跑会在"锚点 0 处"上 sys.exit，还会把 tk_dimens 覆盖回半成品。
    _x = read_text(jp(LAYOUT))
    if '@dimen/tk_btn_gap' in _x and 'android:layout_marginEnd="@dimen/vs_5"' not in _x:
        log('  = 底栏尺寸已静态化，跳过')
        return
    dim = jp('app/src/main/res/values/tk_dimens.xml')
    base = ['<?xml version="1.0" encoding="utf-8"?>', '<resources>',
            '    <dimen name="tk_seek_inset">0dp</dimen>',
            '    <dimen name="tk_time_minw">0dp</dimen>',
            '    <dimen name="tk_time_ts">14dp</dimen>',
            '    <dimen name="tk_row_pad_lr">24dp</dimen>',
            '    <dimen name="tk_time_gap">0.5dp</dimen>',
            '    <dimen name="tk_btn_gap">3dp</dimen>',
            '</resources>']
    write_text(dim, L.join(base) + L)
    # 电视/大屏（小米 X65 等：最小宽度 >= 720dp）
    tv = os.path.join(res, 'values-sw720dp')
    os.makedirs(tv, exist_ok=True)
    write_text(os.path.join(tv, 'tk_dimens.xml'), L.join([
        '<?xml version="1.0" encoding="utf-8"?>', '<resources>',
        '    <dimen name="tk_time_ts">24dp</dimen>',
        '    <dimen name="tk_row_pad_lr">60dp</dimen>',
        '    <dimen name="tk_btn_gap">3dp</dimen>',
        '</resources>']) + L)
    # 手机竖屏：底栏左右贴边
    pt = os.path.join(res, 'values-port')
    os.makedirs(pt, exist_ok=True)
    write_text(os.path.join(pt, 'tk_dimens.xml'), L.join([
        '<?xml version="1.0" encoding="utf-8"?>', '<resources>',
        '    <dimen name="tk_seek_inset">0dp</dimen>',
        '    <dimen name="tk_time_minw">0dp</dimen>',
        '    <dimen name="tk_time_ts">10dp</dimen>',
        '    <dimen name="tk_row_pad_lr">5dp</dimen>',
        '    <dimen name="tk_time_gap">0.6dp</dimen>',
        '    <dimen name="tk_btn_gap">3dp</dimen>',
        '</resources>']) + L)
    log('底栏尺寸：已静态化（手机竖屏贴边 / 手机横屏 24dp / 电视 60dp，inflate 即最终形态，不再起播后突变）')

    lp = jp(LAYOUT)
    x = read_text(lp)
    n = x.count('android:layout_marginEnd="@dimen/vs_5"')
    x = x.replace('android:layout_marginEnd="@dimen/vs_5"', 'android:layout_marginEnd="@dimen/tk_btn_gap"')
    x = x.replace('android:layout_marginRight="@dimen/vs_5"', 'android:layout_marginRight="@dimen/tk_btn_gap"')
    if n < 10:
        fail('按钮间距锚点异常：只找到 %d 处' % n)
    write_text(lp, x)
    log('按钮间距：%d 处改为 @dimen/tk_btn_gap（静态）' % n)

    vp = jp(VOD)
    vc = read_text(vp)
    key = 'private void tkAdaptiveUi() {'
    i = vc.find(key)
    if i < 0:
        fail('tkAdaptiveUi 锚点丢失')
    j = vc.index('{', i)
    depth = 0
    k = j
    while k < len(vc):
        if vc[k] == '{':
            depth += 1
        elif vc[k] == '}':
            depth -= 1
            if depth == 0:
                break
        k += 1
    if depth != 0:
        fail('tkAdaptiveUi 括号没闭合')
    body_new = ('private void tkAdaptiveUi() {' + L +
                '        // tk：尺寸已全部静态化到 dimen（按屏宽/方向自动生效），不再运行时重排' + L +
                '    }')
    vc = vc[:i] + body_new + vc[k + 1:]
    write_text(vp, vc)
    if 'setPadding(edgePx' in read_text(vp):
        fail('运行时 padding 还没去掉')
    log('去掉了起播后的运行时重排（不再先小后大）')


def apply_spacing():
    """
    行距与贴边。上游这批尺寸走的是 mm 副单位（vs_5≈14dp、vs_20≈57dp），
    在电视上会把顶部两行之间撑到能再塞一整行字。这里统一换成固定 dp：
      片名与分辨率缝隙 4dp（2+2）；进度条线到按钮图标 16dp；按钮汉字到底边 10dp。
    固定值天然幂等，重复跑不会变。
    """
    path = jp('app/src/main/res/layout/player_vod_control_view.xml')
    if not os.path.isfile(path):
        return
    tree = ET.parse(path)
    root = tree.getroot()
    A = '{http://schemas.android.com/apk/res/android}'

    def by_id(name):
        for e in root.iter():
            if e.get(A + 'id') == '@+id/' + name:
                return e
        return None

    def put(e, k, v):
        if e is not None and e.get(A + k) != v:
            e.set(A + k, v)
            return 1
        return 0

    n = 0
    # 左上两行：片名 / 分辨率
    n += put(by_id('tv_info_name1'), 'paddingBottom', '2dp')
    n += put(by_id('tv_videosize'), 'layout_marginTop', '2dp')
    n += put(by_id('tv_videosize'), 'paddingTop', '0dp')
    # 右上两行：时间 / 网速
    for tid in ('tv_info_name1', 'tv_videosize', 'tv_screen_display',
                'tv_play_load_net_speed_right_top'):
        n += put(by_id(tid), 'includeFontPadding', 'false')
    n += put(by_id('tv_screen_display'), 'paddingBottom', '2dp')
    n += put(by_id('tv_play_load_net_speed_right_top'), 'layout_marginTop', '2dp')
    n += put(by_id('tv_play_load_net_speed_right_top'), 'paddingTop', '0dp')
    # 底栏上下留白
    n += put(by_id('bottom_container'), 'paddingTop', '12dp')
    n += put(by_id('bottom_container'), 'paddingBottom', '4dp')
    # 进度条行 → 按钮行
    bc = by_id('bottom_container')
    seek_row = None
    if bc is not None:
        for c in list(bc):
            if c.tag == 'LinearLayout':
                seek_row = c
                break
    n += put(seek_row, 'layout_marginBottom', '0dp')
    # 每个按钮的图标距行顶 4dp（原 10dp）
    group = by_id('play_btn_group')
    if group is not None:
        for c in list(group):
            # 0dp 的纯占位项（label / 分隔 / 隐藏按钮）不显示却有右边距 → 会把左右空隙撑成两份
            if c.get(A + 'layout_width') == '0dp' or c.get(A + 'layout_height') == '0dp':
                n += put(c, 'layout_marginEnd', '0dp')
                n += put(c, 'layout_marginRight', '0dp')
                continue
            if c.get(A + 'paddingTop') is not None:
                n += put(c, 'paddingTop', '4dp')
                # 片头尾容器原先没有右边距，会和邻居贴得过近，统一补上
                if c.get(A + 'layout_marginEnd') is None:
                    n += put(c, 'layout_marginEnd', '@dimen/tk_btn_gap')
                # 按钮自身底部留白清零，汉字到屏幕底边只由容器的 4dp 决定
                if c.get(A + 'paddingBottom') is not None:
                    n += put(c, 'paddingBottom', '0dp')
    if n:
        tree.write(path, encoding='utf-8', xml_declaration=True)
        log('行距收紧：顶部两行 4dp、进度条到按钮 16dp、按钮行贴边 12dp（改 %d 处）' % n)
    else:
        log('行距收紧：已是目标值，跳过')


def apply_sort_fallback():
    """切源后首页「分类菜单栏」整排消失的兜底（U104）：
    1) DefaultConfig.adjustSort：源在订阅里配了 categories 白名单、但过滤后一条不剩时，
       退回该源返回的全部分类 —— 上游过滤完为空不回退，表现就是切到该源后分类排只剩「主页」或全空；
    2) HomeActivity：源真的没返回任何分类时，弹一次说明（接口可能失效），不再伪造「全部」分类；
    3) 切源时清掉 skipNextUpdate，避免新源的分类结果被上一轮空态标记吞掉。
    只兜底「一条都没有」的情况，源正常给了分类时行为完全不变。"""
    L = chr(10)
    # ① DefaultConfig.adjustSort 分类白名单过滤后为空 → 回退全部
    p1 = jp('app/src/main/java/com/github/tvbox/osc/util/DefaultConfig.java')
    t = read_text(p1)
    if 'tk：按 categories 白名单过滤完一条不剩' in t:
        log('   = 分类兜底（adjustSort）已存在，跳过')
    else:
        a = '            ArrayList<String> categories = sb.getCategories();'
        if t.count(a) != 1:
            fail('分类兜底锚点丢失：categories（命中 %d 次）' % t.count(a))
        i = t.find(a)
        e = t.find('            } else {', i)
        if e < 0:
            fail('分类兜底锚点丢失：categories 分支收尾')
        ins = ('                // tk：按 categories 白名单过滤完一条不剩 → 退回该源返回的全部分类，' + L
               + '                //     否则首页分类排会只剩「主页」，看着就像菜单栏不见了' + L
               + '                if (data.isEmpty()) {' + L
               + '                    for (MovieSort.SortData sortData : list) {' + L
               + '                        if (sortData.filters == null)' + L
               + '                            sortData.filters = new ArrayList<>();' + L
               + '                        data.add(sortData);' + L
               + '                    }' + L
               + '                }' + L)
        t = t[:e] + ins + t[e:]
        write_text(p1, t)
        log('   + 分类白名单过滤完为空时，回退该源全部分类')

    # ② HomeActivity：一条分类都没有时只提示原因，不伪造分类（U124 起）
    p2 = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/HomeActivity.java')
    t = read_text(p2)
    if 'tkEnsureSort' in t:
        log('   = 分类兜底（tkEnsureSort）已存在，跳过')
    else:
        m = (
            '    // tk：该源一条分类都没返回时，不造假分类，直接说清楚（U124）' + L
            + '    private static boolean tkSortTipShown = false;' + L
            + '    private void tkEnsureSort(java.util.List<com.github.tvbox.osc.bean.MovieSort.SortData> d) {' + L
            + '        try {' + L
            + '            if (d == null) return;' + L
            + '            boolean tkHasReal = false;' + L
            + '            for (com.github.tvbox.osc.bean.MovieSort.SortData s : d) {' + L
            + '                if (s == null) continue;' + L
            + '                if (!"my0".equals(s.id)) { tkHasReal = true; break; }' + L
            + '            }' + L
            + '            if (tkHasReal) { tkSortTipShown = false; return; }' + L
            + '            if (tkSortTipShown) return;' + L
            + '            tkSortTipShown = true;' + L
            + '            Toast.makeText(this, "该源没返回分类，接口可能已失效，换一个源试试", Toast.LENGTH_LONG).show();' + L
            + '        } catch (Throwable ignored) {' + L
            + '        }' + L
            + '    }' + L + L)
        a = '    private boolean dataInitOk = false;'
        if t.count(a) != 1:
            fail('分类兜底锚点丢失：dataInitOk')
        t = t.replace(a, m + a, 1)

        a2 = '                updateSortData(newSortData);'
        if t.count(a2) != 1:
            fail('分类兜底锚点丢失：updateSortData（命中 %d 次）' % t.count(a2))
        t = t.replace(a2, '                tkEnsureSort(newSortData);' + L + a2, 1)

        a3 = ('        } else if (event.type == RefreshEvent.TYPE_HOME_SOURCE_CHANGE) {' + L
              + '            refreshHome(false);')
        if t.count(a3) != 1:
            fail('分类兜底锚点丢失：HOME_SOURCE_CHANGE')
        t = t.replace(a3, ('        } else if (event.type == RefreshEvent.TYPE_HOME_SOURCE_CHANGE) {' + L
                          + '            skipNextUpdate = false; // tk：切源清掉上一轮空态标记，否则新源的分类结果会被吞一次' + L
                          + '            refreshHome(false);'), 1)
        write_text(p2, t)
        log('   + 源无分类时只提示、不再造「全部」格子；切源清空态标记')

def apply_search_source_fix():
    """「指定搜索源」：勾了就只搜勾的，一个都不勾就真的不搜（上游会回退成全部源）。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/SearchHelper.java')
    t = read_text(p)
    if '明确设置过就用设置' in t:
        log('搜索源筛选：已修复，跳过')
        return
    i = t.find('    public static HashMap<String, String> getSourcesForSearch() {')
    if i < 0:
        fail('搜索源锚点丢失：getSourcesForSearch')
    k = t.find('    public static void putCheckedSources', i)
    if k < 0:
        fail('搜索源锚点丢失：putCheckedSources')
    j = t.rfind('    }' + L, i, k)
    if j < 0:
        fail('搜索源锚点丢失：getSourcesForSearch 收尾')
    j += len('    }')
    new = ('    public static HashMap<String, String> getSourcesForSearch() {' + L
           + '        HashMap<String, String> mCheckSources;' + L
           + '        try {' + L
           + '            String api = Hawk.get(HawkConfig.API_URL, "");' + L
           + '            if (api.isEmpty()) return null;' + L
           + '            HashMap<String, HashMap<String, String>> mCheckSourcesForApi =' + L
           + '                    Hawk.get(HawkConfig.SOURCES_FOR_SEARCH, new HashMap<>());' + L
           + '            mCheckSources = mCheckSourcesForApi.get(api);' + L
           + '        } catch (Exception e) {' + L
           + '            return null;' + L
           + '        }' + L
           + '        HashMap<String, String> all = getSources();' + L
           + '        // tk：一个都没勾 = 不指定 → 全部源照搜' + L
           + '        if (mCheckSources == null || mCheckSources.isEmpty()) {' + L
           + '            return all;' + L
           + '        }' + L
           + '        // tk：勾了就只搜勾的；但只认当前源清单里还存在的 key（换订阅后旧 key 会失效），' + L
           + '        //     要是勾选表跟现在的源一个都对不上，就退回全部 —— 绝不能变成“一个都搜不到”。' + L
           + '        HashMap<String, String> hit = new HashMap<>();' + L
           + '        for (String k : mCheckSources.keySet()) {' + L
           + '            if (all.containsKey(k)) hit.put(k, "1");' + L
           + '        }' + L
           + '        return hit.isEmpty() ? all : hit;' + L
           + '    }')
    t = t[:i] + new + t[j:]
    write_text(p, t)
    if '勾选表跟现在的源一个都对不上' not in read_text(p):
        fail('搜索源筛选没写进去')
    log('搜索源筛选：勾哪个只搜哪个；一个不勾/勾选全部失效 = 全源照搜')

    # 每次发起搜索前重读一次勾选，改完勾选不用退出搜索页也能立刻生效
    for rel in ('app/src/main/java/com/github/tvbox/osc/ui/activity/FastSearchActivity.java',
                'app/src/main/java/com/github/tvbox/osc/ui/activity/SearchActivity.java'):
        act = read_text(jp(rel))
        if 'tk勾选重读' in act:
            continue
        head = '    private void search(String title) {' + L
        if head not in act:
            fail('搜索入口锚点丢失：' + rel)
        act = act.replace(head, head + '        // tk勾选重读：每次搜索都按当前勾选走，不沿用进页面时的旧快照' + L
                          + '        initCheckedSourcesForSearch();' + L, 1)
        write_text(jp(rel), act)
    log('搜索源筛选：发起搜索前重读勾选（不沿用旧快照）')


def apply_full_preview_fix():
    """详情页全屏预览必须满屏（旋屏不重建 Activity 时上游不会再设 LayoutParams）。"""
    L = chr(10)
    da = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/DetailActivity.java')
    t = read_text(da)
    if 'tkForceFullPreview' in t:
        log('全屏预览满屏：已存在，跳过')
        return
    a = '    void setFullPreview(boolean full) {'
    if a not in t:
        fail('锚点丢失：setFullPreview')
    blk = ('    // tk：全屏预览必须是满屏。上游只在切换那一刻设一次 LayoutParams，' + L
           + '    // 旋屏时 Activity 不重建就不会再设，容器停在旧尺寸上 —— 实机竖屏底栏就浮在屏幕半空。' + L
           + '    private void tkForceFullPreview() {' + L
           + '        try {' + L
           + '            if (!fullWindows || llPlayerFragmentContainer == null) return;' + L
           + '            llPlayerFragmentContainer.setLayoutParams(new android.widget.FrameLayout.LayoutParams(' + L
           + '                    android.view.ViewGroup.LayoutParams.MATCH_PARENT,' + L
           + '                    android.view.ViewGroup.LayoutParams.MATCH_PARENT));' + L
           + '            llPlayerFragmentContainer.requestLayout();' + L
           + '        } catch (Throwable ignored) {' + L
           + '        }' + L
           + '    }' + L + L)
    t = t.replace(a, blk + a, 1)

    a2 = '        toggleSubtitleTextSize();' + L + '    }' + L + L + '    @Override' + L + '    public void onConfigurationChanged(Configuration newConfig) {'
    if a2 not in t:
        fail('锚点丢失：setFullPreview 收尾')
    t = t.replace(a2, '        toggleSubtitleTextSize();' + L + '        tkForceFullPreview();' + L + '    }' + L + L
                  + '    @Override' + L + '    public void onConfigurationChanged(Configuration newConfig) {', 1)

    a3 = '        super.onConfigurationChanged(newConfig);'
    if a3 not in t:
        fail('锚点丢失：onConfigurationChanged')
    t = t.replace(a3, a3 + L
                  + '        // tk：旋屏后预览容器缓存的是上一个方向的尺寸，清掉重取，并让全屏预览重新铺满' + L
                  + '        windowsPreview = null;' + L
                  + '        tkForceFullPreview();', 1)
    if 'tkForceFullPreview();' not in t or 'windowsPreview = null;' not in t:
        fail('全屏预览满屏没写进去')
    write_text(da, t)
    log('详情页：全屏预览强制满屏 + 旋屏后重取预览尺寸')


TK_MPV_PLAYER = 'package com.github.tvbox.osc.player.thirdparty;\n\nimport android.app.Activity;\nimport android.content.ActivityNotFoundException;\nimport android.content.Intent;\nimport android.content.pm.ApplicationInfo;\nimport android.content.pm.PackageManager;\nimport android.net.Uri;\nimport android.util.Log;\n\nimport com.github.tvbox.osc.base.App;\n\nimport java.util.HashMap;\n\n/**\n * mpv-android（is.xyz.mpv）：解码容错强，AV1/HEVC 支持好。\n * 另外提供 runChooser()：不指定包名，交给系统让用户自选任意能播的应用。\n */\npublic class MpvPlayer {\n    public static final String TAG = "ThirdParty.mpv";\n\n    private static final String PACKAGE_NAME = "is.xyz.mpv";\n\n    private static class MpvPackageInfo {\n        final String packageName;\n\n        MpvPackageInfo(String packageName) {\n            this.packageName = packageName;\n        }\n    }\n\n    private static final MpvPackageInfo[] PACKAGES = {\n            new MpvPackageInfo(PACKAGE_NAME),\n    };\n\n    public static MpvPackageInfo getPackageInfo() {\n        for (MpvPackageInfo pkg : PACKAGES) {\n            try {\n                ApplicationInfo info = App.getInstance().getPackageManager().getApplicationInfo(pkg.packageName, 0);\n                if (info.enabled)\n                    return pkg;\n                else\n                    Log.v(TAG, "mpv package `" + pkg.packageName + "` is disabled.");\n            } catch (PackageManager.NameNotFoundException ex) {\n                Log.v(TAG, "mpv package `" + pkg.packageName + "` does not exist.");\n            }\n        }\n        return null;\n    }\n\n    public static boolean run(Activity activity, String url, String title, String subtitle, HashMap<String, String> headers) {\n        MpvPackageInfo info = getPackageInfo();\n        if (info == null)\n            return false;\n        Intent intent = new Intent(Intent.ACTION_VIEW);\n        intent.setPackage(info.packageName);\n        intent.setDataAndTypeAndNormalize(Uri.parse(url), "video/*");\n        if (title != null && !title.isEmpty())\n            intent.putExtra("title", title);\n        if (subtitle != null && !subtitle.isEmpty())\n            intent.putExtra("subs", subtitle);\n        if (headers != null && !headers.isEmpty()) {\n            StringBuilder sb = new StringBuilder();\n            for (String k : headers.keySet()) {\n                String v = headers.get(k);\n                if (v == null)\n                    continue;\n                if (sb.length() > 0)\n                    sb.append(\'\\n\');\n                sb.append(k).append(": ").append(v);\n            }\n            if (sb.length() > 0)\n                intent.putExtra("http-header-fields", sb.toString());\n        }\n        try {\n            activity.startActivity(intent);\n            return true;\n        } catch (ActivityNotFoundException ex) {\n            Log.e(TAG, "Can\'t run mpv", ex);\n            return false;\n        } catch (Throwable ex) {\n            Log.e(TAG, "Can\'t run mpv", ex);\n            return false;\n        }\n    }\n\n    /** 不指定包名：弹系统选择框，手机里任何注册了 video/* 的应用都能接。 */\n    public static boolean runChooser(Activity activity, String url, String title) {\n        try {\n            Intent intent = new Intent(Intent.ACTION_VIEW);\n            intent.setDataAndTypeAndNormalize(Uri.parse(url), "video/*");\n            if (title != null && !title.isEmpty())\n                intent.putExtra(Intent.EXTRA_TITLE, title);\n            activity.startActivity(Intent.createChooser(intent, "用其他应用播放"));\n            return true;\n        } catch (Throwable ex) {\n            Log.e(TAG, "chooser failed", ex);\n            return false;\n        }\n    }\n}\n'

TK_MP4_ENGINE = '    // ---------------------------------------------------------------- mp4（分段下载：Range 多线程 + 断点续传）\n    private static final int TK_DL_PARTS = 4;                    // 并发段数（ADM/1DM 默认 8，手机 4 更稳）\n    private static final long TK_DL_MIN_PART = 4L * 1024 * 1024; // 单段最小 4MB，太小的文件不切\n\n    static class TkProbe {\n        boolean range = false;\n        long len = -1;\n    }\n\n    /** 用 Range: bytes=0-0 探一次：是否支持分段、文件总长多少。探测失败就走单线程。 */\n    private static TkProbe tkProbe(String url) {\n        TkProbe p = new TkProbe();\n        try {\n            Request.Builder rb = new Request.Builder().url(url).get();\n            rb.header("User-Agent", TK_UA);\n            String ref = refererOf(url);\n            if (ref != null) rb.header("Referer", ref);\n            rb.header("Range", "bytes=0-0");\n            Response r = CLIENT.newCall(rb.build()).execute();\n            try {\n                String cr = r.header("Content-Range");\n                String ar = r.header("Accept-Ranges");\n                if (cr != null && cr.indexOf(\'/\') > 0) {\n                    long v = parseLong(cr.substring(cr.indexOf(\'/\') + 1));\n                    if (v > 0) { p.range = true; p.len = v; }\n                } else if (ar != null && ar.toLowerCase().contains("bytes")) {\n                    long v = r.body() == null ? -1 : r.body().contentLength();\n                    if (v > 0) { p.range = true; p.len = v; }\n                }\n            } finally {\n                try { r.close(); } catch (Throwable ignored) {}\n            }\n        } catch (Throwable ignored) {}\n        return p;\n    }\n\n    private static void downloadMp4(Context ctx, String url, File dir, String name) throws Exception {\n        File out = new File(dir, name + ".mp4");\n        File part = new File(dir, name + ".mp4.part");\n        File meta = new File(dir, name + ".mp4.tkdl");\n        TkProbe p = tkProbe(url);\n        if (p.range && p.len >= TK_DL_MIN_PART * 2L) {\n            try {\n                tkSegmented(ctx, url, part, meta, p.len, name);\n            } catch (RuntimeException e) {\n                String m = e.getMessage();\n                if (m != null && m.indexOf("不支持分段") >= 0) {\n                    try { if (meta.exists()) meta.delete(); } catch (Throwable ignored) {}\n                    try { if (part.exists()) part.delete(); } catch (Throwable ignored) {}\n                    tkSingle(ctx, url, part, name);\n                } else {\n                    throw e;\n                }\n            }\n        } else {\n            tkSingle(ctx, url, part, name);\n        }\n        try { if (out.exists()) out.delete(); } catch (Throwable ignored) {}\n        if (!part.renameTo(out)) {\n            java.io.FileInputStream in = new java.io.FileInputStream(part);\n            java.io.FileOutputStream fo = new java.io.FileOutputStream(out);\n            try {\n                byte[] bb = new byte[128 * 1024];\n                int n;\n                while ((n = in.read(bb)) > 0) fo.write(bb, 0, n);\n            } finally {\n                try { in.close(); } catch (Throwable ignored) {}\n                try { fo.close(); } catch (Throwable ignored) {}\n            }\n            try { part.delete(); } catch (Throwable ignored) {}\n        }\n        try { meta.delete(); } catch (Throwable ignored) {}\n        if (out.length() <= 0) throw new RuntimeException("没有下到任何数据（源可能需要特定请求头或已过期）");\n        scan(ctx, out);\n        done(ctx, name, true, out.getAbsolutePath());\n    }\n\n    /** 分段下载：N 段并发抢活干，各写各的偏移；进度每 2 秒落一次 .tkdl，断了再点就接着下。 */\n    private static void tkSegmented(final Context ctx, final String url, final File part,\n                                    final File meta, final long total, final String name) throws Exception {\n        long segSize = total / TK_DL_PARTS;\n        if (segSize < TK_DL_MIN_PART) segSize = TK_DL_MIN_PART;\n        int n = (int) ((total + segSize - 1) / segSize);\n        if (n < 1) n = 1;\n        if (n > 8) n = 8;\n        final long[] st = new long[n];\n        final long[] en = new long[n];\n        final long[] got = new long[n];\n        long cur = 0;\n        for (int i = 0; i < n; i++) {\n            st[i] = cur;\n            en[i] = Math.min(total, cur + segSize) - 1;\n            cur = en[i] + 1;\n        }\n        boolean resume = false;\n        if (meta.exists() && part.exists() && part.length() == total) {\n            java.io.BufferedReader br = null;\n            try {\n                br = new java.io.BufferedReader(new java.io.InputStreamReader(\n                        new java.io.FileInputStream(meta), "UTF-8"));\n                String line;\n                int idx = 0;\n                boolean okMeta = true;\n                while ((line = br.readLine()) != null) {\n                    String s = line.trim();\n                    if (s.length() == 0) continue;\n                    String[] f = s.split("\\\\s+");\n                    if (idx >= n || f.length < 4) { okMeta = false; break; }\n                    if (parseLong(f[0]) != idx || parseLong(f[1]) != st[idx] || parseLong(f[2]) != en[idx]) {\n                        okMeta = false;\n                        break;\n                    }\n                    long g = parseLong(f[3]);\n                    long need = en[idx] - st[idx] + 1;\n                    got[idx] = g < 0 ? 0 : (g > need ? need : g);\n                    idx++;\n                }\n                resume = okMeta && idx == n;\n            } catch (Throwable t) {\n                resume = false;\n            } finally {\n                try { if (br != null) br.close(); } catch (Throwable ignored) {}\n            }\n        }\n        if (!resume) {\n            for (int i = 0; i < n; i++) got[i] = 0;\n            try { if (meta.exists()) meta.delete(); } catch (Throwable ignored) {}\n            java.io.RandomAccessFile f0 = new java.io.RandomAccessFile(part, "rw");\n            try {\n                f0.setLength(total);\n            } finally {\n                try { f0.close(); } catch (Throwable ignored) {}\n            }\n        }\n        final java.util.concurrent.atomic.AtomicLong have = new java.util.concurrent.atomic.AtomicLong(0);\n        for (int i = 0; i < n; i++) have.addAndGet(got[i]);\n        final java.util.concurrent.atomic.AtomicInteger next = new java.util.concurrent.atomic.AtomicInteger(0);\n        final java.util.concurrent.atomic.AtomicInteger alive = new java.util.concurrent.atomic.AtomicInteger(n);\n        final java.util.ArrayList<Throwable> errs = new java.util.ArrayList<Throwable>();\n        for (int w = 0; w < n; w++) {\n            Thread t = new Thread(new Runnable() {\n                @Override\n                public void run() {\n                    try {\n                        java.io.RandomAccessFile f = new java.io.RandomAccessFile(part, "rw");\n                        try {\n                            byte[] buf = new byte[256 * 1024];\n                            while (true) {\n                                int i = next.getAndIncrement();\n                                if (i >= st.length) break;\n                                long need = en[i] - st[i] + 1;\n                                int attempt = 0;\n                                while (got[i] < need) {\n                                    attempt++;\n                                    try {\n                                        Request.Builder rb = new Request.Builder().url(url).get();\n                                        rb.header("User-Agent", TK_UA);\n                                        String ref = refererOf(url);\n                                        if (ref != null) rb.header("Referer", ref);\n                                        rb.header("Range", "bytes=" + (st[i] + got[i]) + "-" + en[i]);\n                                        Response r = CLIENT.newCall(rb.build()).execute();\n                                        try {\n                                            if (r.code() == 200) throw new RuntimeException("源忽略 Range（不支持分段）");\n                                            if (!r.isSuccessful()) throw new RuntimeException("HTTP " + r.code());\n                                            ResponseBody b = r.body();\n                                            if (b == null) throw new RuntimeException("空响应");\n                                            java.io.InputStream in = b.byteStream();\n                                            int rd;\n                                            while ((rd = in.read(buf)) > 0) {\n                                                long room = need - got[i];\n                                                if (room <= 0) break;\n                                                int use = (int) Math.min((long) rd, room);\n                                                f.seek(st[i] + got[i]);\n                                                f.write(buf, 0, use);\n                                                synchronized (got) {\n                                                    got[i] += use;\n                                                    have.addAndGet(use);\n                                                }\n                                            }\n                                        } finally {\n                                            try { r.close(); } catch (Throwable ignored) {}\n                                        }\n                                        attempt = 0;\n                                    } catch (Throwable e) {\n                                        if (attempt >= 3) {\n                                            synchronized (errs) { errs.add(e); }\n                                            break;\n                                        }\n                                        try {\n                                            Thread.sleep(600L * attempt);\n                                        } catch (InterruptedException ie) {\n                                            return;\n                                        }\n                                    }\n                                }\n                            }\n                        } finally {\n                            try { f.close(); } catch (Throwable ignored) {}\n                        }\n                    } catch (Throwable e) {\n                        synchronized (errs) { errs.add(e); }\n                    } finally {\n                        alive.decrementAndGet();\n                    }\n                }\n            }, "tk-dl-" + w);\n            t.setDaemon(true);\n            t.start();\n        }\n        long lastMeta = 0;\n        while (alive.get() > 0) {\n            try {\n                Thread.sleep(700);\n            } catch (InterruptedException ie) {\n                break;\n            }\n            progressBytes(ctx, name, have.get(), total);\n            long now = System.currentTimeMillis();\n            if (now - lastMeta > 2000) {\n                lastMeta = now;\n                tkSaveMeta(meta, st, en, got);\n            }\n        }\n        tkSaveMeta(meta, st, en, got);\n        progressBytes(ctx, name, have.get(), total);\n        if (!errs.isEmpty()) {\n            Throwable e = errs.get(0);\n            String m = e.getMessage();\n            throw new RuntimeException("下载中断（断点已存，再点一次会接着下）："\n                    + (m == null ? e.getClass().getSimpleName() : m));\n        }\n    }\n\n    /** 断点文件：每段一行「序号 起点 终点 已下字节」。先写 .tmp 再改名，避免半行。 */\n    private static void tkSaveMeta(File meta, long[] st, long[] en, long[] got) {\n        try {\n            java.io.File tmp = new java.io.File(meta.getAbsolutePath() + ".tmp");\n            java.io.PrintWriter w = new java.io.PrintWriter(new java.io.BufferedWriter(\n                    new java.io.OutputStreamWriter(new java.io.FileOutputStream(tmp), "UTF-8")));\n            try {\n                synchronized (got) {\n                    for (int i = 0; i < st.length; i++) {\n                        w.println(i + " " + st[i] + " " + en[i] + " " + got[i]);\n                    }\n                }\n                w.flush();\n            } finally {\n                try { w.close(); } catch (Throwable ignored) {}\n            }\n            try { if (meta.exists()) meta.delete(); } catch (Throwable ignored) {}\n            if (!tmp.renameTo(meta)) {\n                try { tmp.delete(); } catch (Throwable ignored) {}\n            }\n        } catch (Throwable ignored) {}\n    }\n\n    /** 单连接下载（源不支持 Range / 文件太小时走这里），同样支持 .part 续传与 3 次重试。 */\n    private static void tkSingle(Context ctx, String url, File part, String name) throws Exception {\n        long have = part.exists() ? part.length() : 0;\n        for (int attempt = 0; attempt < 3; attempt++) {\n            try {\n                Request.Builder rb = new Request.Builder().url(url).get();\n                rb.header("User-Agent", TK_UA);\n                String ref = refererOf(url);\n                if (ref != null) rb.header("Referer", ref);\n                if (have > 0) rb.header("Range", "bytes=" + have + "-");\n                Response r = CLIENT.newCall(rb.build()).execute();\n                try {\n                    if (!r.isSuccessful()) throw new RuntimeException("HTTP " + r.code());\n                    if (have > 0 && r.code() == 200) {\n                        have = 0;\n                        try { if (part.exists()) part.delete(); } catch (Throwable ignored) {}\n                    }\n                    ResponseBody b = r.body();\n                    if (b == null) throw new RuntimeException("空响应");\n                    long total = b.contentLength() > 0 ? have + b.contentLength() : -1;\n                    java.io.RandomAccessFile f = new java.io.RandomAccessFile(part, "rw");\n                    try {\n                        f.seek(have);\n                        java.io.InputStream in = b.byteStream();\n                        byte[] buf = new byte[128 * 1024];\n                        int rd;\n                        long last = 0;\n                        while ((rd = in.read(buf)) > 0) {\n                            f.write(buf, 0, rd);\n                            have += rd;\n                            long now = System.currentTimeMillis();\n                            if (now - last > 700) {\n                                last = now;\n                                progressBytes(ctx, name, have, total);\n                            }\n                        }\n                    } finally {\n                        try { f.close(); } catch (Throwable ignored) {}\n                    }\n                    if (total > 0 && have < total) throw new RuntimeException("数据不完整：" + have + "/" + total);\n                } finally {\n                    try { r.close(); } catch (Throwable ignored) {}\n                }\n                return;\n            } catch (Throwable e) {\n                if (attempt >= 2) {\n                    String m = e.getMessage();\n                    throw new RuntimeException(m == null ? "下载失败" : m);\n                }\n                try {\n                    Thread.sleep(600L * (attempt + 1));\n                } catch (InterruptedException ie) {\n                    return;\n                }\n                have = part.exists() ? part.length() : 0;\n            }\n        }\n    }\n\n    /** 按字节报进度：列表和通知都显示百分比。 */\n    private static void progressBytes(Context ctx, String name, long done, long total) {\n        try {\n            int pct = total > 0 ? (int) (done * 100 / total) : 0;\n            if (pct < 0) pct = 0;\n            if (pct > 100) pct = 100;\n            Job j = CUR;\n            if (j != null) {\n                j.done = pct;\n                j.total = 100;\n            }\n            NotificationManager nm = (NotificationManager) ctx.getSystemService(Context.NOTIFICATION_SERVICE);\n            if (nm == null) return;\n            if (Build.VERSION.SDK_INT >= 26) {\n                nm.createNotificationChannel(new NotificationChannel(CHANNEL, "下载", NotificationManager.IMPORTANCE_LOW));\n            }\n            NotificationCompat.Builder b = new NotificationCompat.Builder(ctx, CHANNEL)\n                    .setSmallIcon(android.R.drawable.stat_sys_download)\n                    .setContentTitle("正在下载 " + name)\n                    .setContentText(pct + "%   " + tkSize(done) + " / " + (total > 0 ? tkSize(total) : "?"))\n                    .setProgress(100, pct, false)\n                    .setOngoing(true)\n                    .setOnlyAlertOnce(true);\n            nm.notify(NOTI_ID, b.build());\n        } catch (Throwable ignored) {}\n    }\n\n    private static String tkSize(long v) {\n        if (v <= 0) return "0MB";\n        java.util.Locale lo = java.util.Locale.US;\n        if (v < 1048576L) return String.format(lo, "%dKB", v / 1024L);\n        return String.format(lo, "%.1fMB", v / 1048576.0);\n    }\n\n'

TK_HLS_ENGINE = '        int total = segs.size();\n        int doneCount = 0;\n        final byte[] fKey = key;\n        final String fIv = ivHex;\n        final Object lk = new Object();\n        final java.util.HashMap<Integer, byte[]> ahead = new java.util.HashMap<Integer, byte[]>();\n        final int[] state = new int[]{0, 0};\n        int workers = Math.min(4, Math.max(1, total));\n        final int window = 12;\n        final java.util.List<String> segList = segs;\n        final java.util.concurrent.atomic.AtomicInteger cursor = new java.util.concurrent.atomic.AtomicInteger(0);\n        for (int w = 0; w < workers; w++) {\n            Thread t = new Thread(new Runnable() {\n                @Override\n                public void run() {\n                    while (true) {\n                        int idx = cursor.getAndIncrement();\n                        if (idx >= segList.size()) return;\n                        synchronized (lk) {\n                            while (idx - state[0] >= window && state[1] == 0) {\n                                try {\n                                    lk.wait(300);\n                                } catch (InterruptedException ie) {\n                                    return;\n                                }\n                            }\n                        }\n                        if (state[1] != 0) return;\n                        byte[] data = getBytesRetry(segList.get(idx), 3);\n                        if (data != null && fKey != null) {\n                            try {\n                                data = decrypt(data, fKey, iv(fIv, idx));\n                            } catch (Throwable e) {\n                                data = null;\n                            }\n                        }\n                        if (data == null) {\n                            synchronized (lk) {\n                                state[1] = 1;\n                                lk.notifyAll();\n                            }\n                            return;\n                        }\n                        synchronized (lk) {\n                            ahead.put(Integer.valueOf(idx), data);\n                            lk.notifyAll();\n                        }\n                    }\n                }\n            }, "tk-seg-" + w);\n            t.setDaemon(true);\n            t.start();\n        }\n        try {\n            for (int i = 0; i < total; i++) {\n                byte[] data = null;\n                synchronized (lk) {\n                    while (!ahead.containsKey(Integer.valueOf(i)) && state[1] == 0) {\n                        try {\n                            lk.wait(500);\n                        } catch (InterruptedException ie) {\n                            break;\n                        }\n                    }\n                    data = ahead.remove(Integer.valueOf(i));\n                    state[0] = i + 1;\n                    lk.notifyAll();\n                }\n                if (data == null) {\n                    throw new RuntimeException("分片 " + (i + 1) + "/" + total + " 没下到（源可能限流或地址过期）");\n                }\n                if (data.length > 0) bos.write(data);\n                doneCount++;\n                if (doneCount % 5 == 0 || doneCount == total) progress(ctx, name, doneCount, total);\n            }\n        } finally {\n            try {\n                bos.flush();\n                bos.close();\n            } catch (Throwable ignored) {\n            }\n        }\n'

def apply_ext_player():
    """外播扩展：
    1) 新增 thirdparty/MpvPlayer（is.xyz.mpv）—— 解码容错强；
    2) 新增第 16 项「用其他应用打开」，交给系统选择框，任何能播的应用都能接；
    3) 挂进 PlayerHelper 的名单/存在检测/分发，播放页长按「播放器」即可选到。
    只加分支，不改原有 7 个播放器（IJK/Exo/MX/Reex/Kodi/附近TVBox/VLC）。"""
    L = chr(10)
    dst = jp('app/src/main/java/com/github/tvbox/osc/player/thirdparty/MpvPlayer.java')
    write_text(dst, TK_MPV_PLAYER)
    log('外播扩展：写入 MpvPlayer.java')

    fp = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(fp)

    if 'import com.github.tvbox.osc.player.thirdparty.MpvPlayer;' not in t:
        a = 'import com.github.tvbox.osc.player.thirdparty.MXPlayer;'
        if t.count(a) != 1:
            fail('外播锚点丢失：MXPlayer import', 'apply_ext_player')
        t = t.replace(a, a + L + 'import com.github.tvbox.osc.player.thirdparty.MpvPlayer;', 1)

    if 'playersInfo.put(15' not in t:
        # 14 那行的名字被「按钮简称」补丁改过（VLC播放器 → VLC），所以只认行首、不认名字
        i = t.find('            playersInfo.put(14, ')
        if i < 0:
            fail('外播锚点丢失：playersInfo 14', 'apply_ext_player')
        j = t.index(L, i)
        t = t[:j] + L + '            playersInfo.put(15, "mpv");' + L + '            playersInfo.put(16, "其他");' + t[j:]

    if 'playersExist.put(15' not in t:
        i = t.find('            playersExist.put(14, ')
        if i < 0:
            fail('外播锚点丢失：playersExist 14', 'apply_ext_player')
        j = t.index(L, i)
        t = t[:j] + L + '            playersExist.put(15, MpvPlayer.getPackageInfo() != null);' + L + '            playersExist.put(16, true);' + t[j:]

    if 'case 15:' not in t:
        a = ('            case 14: {' + L
             + '                callResult = VlcPlayer.run(activity, url, title, subtitle, progress);' + L
             + '                break;' + L
             + '            }')
        if t.count(a) != 1:
            fail('外播锚点丢失：runExternalPlayer case 14', 'apply_ext_player')
        t = t.replace(a, a + L
                      + '            case 15: {' + L
                      + '                callResult = MpvPlayer.run(activity, url, title, subtitle, headers);' + L
                      + '                break;' + L
                      + '            }' + L
                      + '            case 16: {' + L
                      + '                callResult = MpvPlayer.runChooser(activity, url, title);' + L
                      + '                break;' + L
                      + '            }', 1)

    if 'MpvPlayer.getPackageInfo' not in t or 'case 16:' not in t:
        fail('外播扩展注入后自检失败', 'apply_ext_player')
    write_text(fp, t)
    log('外播扩展：PlayerHelper 已加 mpv(15) / 其他应用(16)')


def apply_tune_play():
    """播放微调：
    1) IJK 点播解码线程：写死 2 → 按 CPU 核数取 min(4, max(2, 核数/2))；
    2) 每集起播时在提示条显示「域名 · HLS/直链」——一眼分清是解析站中转限速还是源端供不上。
    不动解码器选择、不动比例、不动缓冲。"""
    L = chr(10)

    fp = jp('app/src/main/java/com/github/tvbox/osc/player/IjkMediaPlayer.java')
    t = read_text(fp)
    old = '            mMediaPlayer.setOption(tv.danmaku.ijk.media.player.IjkMediaPlayer.OPT_CATEGORY_CODEC, "threads", "2");'
    new = '            mMediaPlayer.setOption(tv.danmaku.ijk.media.player.IjkMediaPlayer.OPT_CATEGORY_CODEC, "threads", "" + Math.max(2, Math.min(4, Runtime.getRuntime().availableProcessors() / 2)));'
    if new in t:
        log('播放微调：IJK 线程已是自适应，跳过')
    elif old in t:
        write_text(fp, t.replace(old, new, 1))
        log('播放微调：IJK 解码线程 2 → 按核数(2~4)')
    else:
        fail('播放微调锚点丢失：IJK 点播 threads', 'apply_tune_play')

    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    pt = read_text(pf)
    if 'tkSrcOf' not in pt:
        anc = chr(10) + '                stopParse();'
        if pt.count(anc) != 1:
            fail('播放微调锚点丢失：runOnUiThread 里的 stopParse', 'apply_tune_play')
        ins = (anc
               + '                try {' + L
               + '                    String tkSrc = tkSrcOf(finalUrl);' + L
               + '                    if (!tkSrc.isEmpty()) setTip("线路 " + tkSrc, false, false);' + L
               + '                } catch (Throwable ignored) {}')
        pt = pt.replace(anc, ins, 1)

        h_anc = '    private String attachProxySiteKey(String url) {'
        if pt.count(h_anc) != 1:
            fail('播放微调锚点丢失：attachProxySiteKey', 'apply_tune_play')
        helper = ('    /** tk：把播放地址折成「域名 · HLS/直链/本地代理」，用来判断是不是解析站中转限速。 */' + L
                  + '    private String tkSrcOf(String u) {' + L
                  + '        try {' + L
                  + '            if (u == null || u.isEmpty()) return "";' + L
                  + '            String low = u.toLowerCase();' + L
                  + '            String host = android.net.Uri.parse(u).getHost();' + L
                  + '            if (host == null || host.isEmpty()) {' + L
                  + '                host = low.startsWith("http") ? "未知域名" : "本地代理";' + L
                  + '            }' + L
                  + '            String type;' + L
                  + '            if (low.contains(".m3u8")) type = "HLS";' + L
                  + '            else if (low.contains(".mpd")) type = "DASH";' + L
                  + '            else if (low.contains("proxy?") || low.startsWith("http://127.0.0.1")) type = "本地代理";' + L
                  + '            else type = "直链";' + L
                  + '            return host + " · " + type;' + L
                  + '        } catch (Throwable e) {' + L
                  + '            return "";' + L
                  + '        }' + L
                  + '    }' + L + L)
        pt = pt.replace(h_anc, helper + h_anc, 1)
        write_text(pf, pt)
        log('播放微调：起播提示已显示「域名 · 类型」')
    else:
        log('播放微调：地址提示已存在，跳过')


def apply_download_engine():
    """ADM/1DM 式下载内核：
    1) mp4 直链：自研多线程分段（HTTP Range）+ 断点续传（.part/.tkdl）+ 每段 3 次重试，替代系统 DownloadManager；
    2) m3u8：分片 4 线程并发 + 12 片预取窗口，主线程按序落盘（内存占用有上限，不整片驻留）。
    只在 TkDownloader.java 里换实现，队列/UI/通知/权限逻辑一行不动。"""
    fp = jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloader.java')
    t = read_text(fp)
    if 'tkSegmented' in t:
        log('下载内核：已是分段版，跳过')
        return

    MP4 = TK_MP4_ENGINE
    i0 = t.find('    // ---------------------------------------------------------------- mp4')
    i1 = t.find('    // ---------------------------------------------------------------- m3u8')
    if i0 < 0 or i1 <= i0:
        fail('下载内核锚点丢失：mp4/m3u8 分隔注释', 'apply_download_engine')
    t = t[:i0] + MP4 + t[i1:]

    HLS = TK_HLS_ENGINE
    j0 = t.find('        int total = segs.size();')
    j1 = t.find('        if (out.length() <= 0) throw new RuntimeException("没有下到任何数据', j0 + 1)
    if j0 < 0 or j1 <= j0:
        fail('下载内核锚点丢失：m3u8 顺序下载段', 'apply_download_engine')
    t = t[:j0] + HLS + t[j1:]

    if t.count('tkSegmented') < 2 or 'tkSaveMeta' not in t:
        fail('下载内核注入后自检失败', 'apply_download_engine')
    write_text(fp, t)
    log('下载内核：mp4 改 %d 段并发+断点续传；m3u8 改 4 线程预取' % 4)


def apply_download_anywhere():
    """详情页加「下载」按钮；播放时把真实地址记进 TkUrlMemo，之后不播放也能下。"""
    L = chr(10)
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkUrlMemo.java'), TK_URL_MEMO_JAVA)
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloadPicker.java'), TK_DL_PICKER_JAVA)
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloadCenter.java'), TK_DL_CENTER_JAVA)

    lay = jp('app/src/main/res/layout/activity_detail.xml')
    x = read_text(lay)

    def _tune_dl(seg):
        """把「下载」按钮收成按文字自适应的窄按钮。
        这一排前面已经有 5 个 vs_120（约 107dp）的按钮，再塞一个同宽的会顶出父容器，
        圆角背景右边被裁掉——实机上看到的「底板显示不全」就是这个溢出。
        """
        seg = seg.replace('android:layout_width="@dimen/vs_120"',
                          'android:layout_width="wrap_content"', 1)
        if 'android:minWidth' not in seg:
            seg = (seg.replace('android:layout_width="wrap_content"',
                               'android:layout_width="wrap_content"'
                               + L + '                        android:minWidth="@dimen/vs_80"'
                               + L + '                        android:paddingLeft="@dimen/vs_10"'
                               + L + '                        android:paddingRight="@dimen/vs_10"', 1))
        seg = seg.replace('android:layout_marginEnd="@dimen/vs_10"',
                          'android:layout_marginEnd="0dp"')
        seg = seg.replace('android:layout_marginRight="@dimen/vs_10"',
                          'android:layout_marginRight="0dp"')
        return seg

    if '@+id/tvDownload' not in x:
        k = x.find('@+id/tvChangeSource')
        if k < 0:
            fail('详情页布局锚点丢失：tvChangeSource')
        st = x.rfind('<TextView', 0, k)
        ind = st
        while ind > 0 and x[ind - 1] in ' \t':
            ind -= 1
        indent = x[ind:st]
        en = x.find('/>', k) + 2
        node = x[st:en]
        if 'layout_marginEnd' not in node:
            node = node.replace('android:layout_width="@dimen/vs_120"',
                                'android:layout_width="@dimen/vs_120"' + L
                                + '                        android:layout_marginEnd="@dimen/vs_10"' + L
                                + '                        android:layout_marginRight="@dimen/vs_10"', 1)
        btn = (node.replace('@+id/tvChangeSource', '@+id/tvDownload')
               .replace('@drawable/button_detail_change_source', '@drawable/button_detail_collect')
               .replace('android:text="切源"', 'android:text="下载"'))
        btn = _tune_dl(btn)
        x = x[:st] + node + L + indent + btn + x[en:]
        write_text(lay, x)
        log('详情页新增按钮：下载（紧跟切源右侧，宽度按文字自适应，不再溢出）')
    else:
        # 老树里可能还是 107dp 宽，就地修正
        m = re.search(r'<TextView[^>]*@\+id/tvDownload[^>]*/>', x, re.S)
        if m and 'android:layout_width="wrap_content"' not in m.group(0):
            x = x[:m.start()] + _tune_dl(m.group(0)) + x[m.end():]
            write_text(lay, x)
            log('详情页下载按钮：宽度已收回自适应（修掉溢出裁切）')
        else:
            log('详情页下载按钮已存在，跳过布局')

    da = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/DetailActivity.java')
    t = read_text(da)
    if 'tvDownload' not in t:
        a = '    private TextView tvChangeSource;'
        if a not in t:
            fail('详情页锚点丢失：tvChangeSource 字段')
        t = t.replace(a, a + L + '    private TextView tvDownload;', 1)
        a = '        tvChangeSource = findViewById(R.id.tvChangeSource);'
        if a not in t:
            fail('详情页锚点丢失：tvChangeSource 绑定')
        t = t.replace(a, a + L + '        tvDownload = findViewById(R.id.tvDownload);', 1)
        a = '        tvChangeSource.setOnClickListener(new View.OnClickListener() {'
        if a not in t:
            fail('详情页锚点丢失：tvChangeSource 点击')
        block = ('        if (tvDownload != null) {' + L
                 + '            tvDownload.setOnClickListener(new View.OnClickListener() {' + L
                 + '                @Override' + L
                 + '                public void onClick(View v) {' + L
                 + '                    FastClickCheckUtil.check(v);' + L
                 + '                    try {' + L
                 + '                        if (vodInfo == null) return;' + L
                 + '                        com.github.tvbox.osc.util.TkDownloadPicker.show((android.content.Context) DetailActivity.this, vodInfo);' + L
                 + '                    } catch (Throwable ignored) {' + L
                 + '                    }' + L
                 + '                }' + L
                 + '            });' + L
                 + '        }' + L)
        t = t.replace(a, block + a, 1)
        write_text(da, t)
        log('详情页：下载按钮已接上选集框')
    else:
        log('详情页下载按钮代码已存在，跳过')
    # 按钮上的字跟着任务走：下载 → 下载 3/10，长按看列表
    t = read_text(da)
    if 'TkDownloadCenter.bind' not in t:
        a = '        tvDownload = findViewById(R.id.tvDownload);'
        if a not in t:
            fail('详情页锚点丢失：tvDownload 绑定（状态显示）')
        t = t.replace(a, a + L + '        com.github.tvbox.osc.util.TkDownloadCenter.bind(tvDownload);', 1)
        write_text(da, t)
        log('详情页：下载按钮已接状态显示（进度/完成/失败）')

    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    # 旧的下载弹窗实现（含自己的判断逻辑）统一换成 Picker
    i = t.find('    public void tkShowDownloadDialog() {')
    if i >= 0 and 'TkDownloadPicker.show(requireContext()' not in t:
        j = t.find(L + '    }' + L, i)
        if j > 0:
            t = t[:i] + TK_DL_DIALOG.strip(L) + L + t[j + len(L + '    }' + L):]
    # 播放页拿到真实地址就记账
    if 'TkUrlMemo.remember' not in t:
        a = '    void playUrl(String url, HashMap<String, String> headers) {'
        if a not in t:
            fail('地址记账锚点丢失：playUrl')
        t = t.replace(a, a + L
                      + '        try {' + L
                      + '            com.github.tvbox.osc.util.TkUrlMemo.remember(mVodInfo, url);' + L
                      + '        } catch (Throwable ignored) {' + L
                      + '        }', 1)
    write_text(pf, t)
    if 'TkUrlMemo.remember' not in read_text(pf):
        fail('地址记账没写进 PlayFragment')
    for f in ('TkUrlMemo.java', 'TkDownloadPicker.java', 'TkDownloadCenter.java'):
        if not os.path.isfile(jp('app/src/main/java/com/github/tvbox/osc/util', f)):
            fail('新文件没生成：' + f)
    log('下载链路：详情页入口 + 地址记忆 + UA/Referer 已就绪')


def apply_parse_hardening():
    """解析接口时好时坏：同一条线路内自动换解析器重试（最多 3 个），失败提示给清楚。"""
    L = chr(10)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkNextParse(' in t:
        log('解析加固：已存在，跳过')
        return

    a = '    private String parseFlag;'
    if a not in t:
        fail('解析加固锚点丢失：parseFlag 字段')
    t = t.replace(a, a + L
                  + '    private String tkParseName = "";' + L
                  + '    private final java.util.ArrayList<String> tkParseTried = new java.util.ArrayList<String>();', 1)

    a = '    private void doParse(ParseBean pb) {' + L + '        stopParse();'
    if a not in t:
        fail('解析加固锚点丢失：doParse')
    t = t.replace(a, '    private void doParse(ParseBean pb) {' + L
                  + '        try {' + L
                  + '            tkParseName = (pb == null || pb.getName() == null) ? "" : pb.getName();' + L
                  + '        } catch (Throwable ignored) {' + L
                  + '        }' + L
                  + '        stopParse();', 1)

    a = '        parseFlag = flag;'
    if a not in t:
        fail('解析加固锚点丢失：initParse')
    t = t.replace(a, a + L + '        try { tkParseTried.clear(); } catch (Throwable ignored) { }', 1)

    method = (
        '    /** 解析失败时在同一条线路里换下一个 json 解析器再试，最多试 3 个。 */' + L
        + '    private boolean tkNextParse() {' + L
        + '        try {' + L
        + '            java.util.List<ParseBean> all = ApiConfig.get().getParseBeanList();' + L
        + '            if (all == null || all.size() < 2) return false;' + L
        + '            if (tkParseTried.isEmpty()) tkParseTried.add(tkParseName);' + L
        + '            for (ParseBean pb : all) {' + L
        + '                if (pb == null || pb.getType() != 1) continue;' + L
        + '                String nm = pb.getName();' + L
        + '                if (nm == null) nm = "";' + L
        + '                if (tkParseTried.contains(nm)) continue;' + L
        + '                if (tkParseTried.size() >= 3) break;' + L
        + '                tkParseTried.add(nm);' + L
        + '                doParse(pb);' + L
        + '                try {' + L
        + '                    Toast.makeText(mContext, "解析失败，换解析器重试：" + nm, Toast.LENGTH_SHORT).show();' + L
        + '                } catch (Throwable ignored) {' + L
        + '                }' + L
        + '                return true;' + L
        + '            }' + L
        + '        } catch (Throwable ignored) {' + L
        + '        }' + L
        + '        return false;' + L
        + '    }' + L + L)
    a = '    private void doParse(ParseBean pb) {'
    t = t.replace(a, method + a, 1)

    # errorWithRetry 内：解析类错误先横向换解析器
    k = t.find('    void errorWithRetry(String err, boolean finish) {')
    if k < 0:
        fail('解析加固锚点丢失：errorWithRetry')
    q = t.find('        if (!autoRetry()) {', k)
    if q < 0:
        fail('解析加固锚点丢失：autoRetry 调用')
    hook = ('        // 解析接口时好时坏：同一线路先横向换一个解析器重试（最多 3 个），' + L
            + '        // 都失败才落到原来的换线路/换播放器逻辑，避免一挂就直接换源。' + L
            + '        if (err != null && err.indexOf("解析") >= 0 && webPlayUrl == null && tkNextParse()) return;' + L)
    t = t[:q] + hook + t[q:]
    write_text(pf, t)
    log('解析加固：同线路自动换解析器重试（最多 3 个）')


def apply_slot_align():
    """收尾清理：清掉片头/片尾时间格上历史遗留的左右外边距（宽度只由「时间宽 + 2dp + 2dp」决定），
    并校验旋屏图标描边仍是 0.6。对齐本身由布局段写死，不在这里调。"""
    path = jp(LAYOUT)
    tree = ET.parse(path)
    root = tree.getroot()
    # 片头尾格子内部只有上下两层（时间 / 汉字），自身不再需要任何左右外边距；
    # 早先为了把 00:00 往里挪而给它们加过 marginEnd，反而把容器撑宽，
    # 这里统一清掉，容器宽度只由「时间宽 + 2dp + 2dp」决定。
    changed = 0
    # 只处理已废弃的 tk_slot 容器；片头/片尾汉字现在是有意保留右边距的正常按钮，
    # 这里若继续清它的 margin，就会和 ⑧ 写进去的值打架（顺序一变立刻错位）。
    for nid in ('tk_slot_start', 'tk_slot_end'):
        v = find_id(root, nid)
        if v is None:
            continue
        for k in ('layout_marginEnd', 'layout_marginRight', 'layout_marginStart', 'layout_marginLeft'):
            if v.get(A + k) is not None:
                v.attrib.pop(A + k, None)
                changed += 1
    if changed:
        tree.write(path, encoding='utf-8', xml_declaration=True)
    root2 = ET.parse(path).getroot()
    for nid in ('tk_slot_start', 'tk_slot_end'):
        v = find_id(root2, nid)
        if v is not None and (v.get(A + 'layout_marginEnd') is not None
                              or v.get(A + 'layout_marginStart') is not None):
            fail('左右外边距没清干净：' + nid)
    if changed:
        log('片头尾对齐：清掉历史残留的左右外边距 %d 处' % changed)
    else:
        log('片头尾对齐：布局段已定稿，没有历史残留要清（这一步 0 改动是正常的）')

    hp = jp('app/src/main/res/drawable/htov.xml')
    if os.path.exists(hp):
        hx = read_text(hp)
        if 'android:strokeWidth="0.6"' not in hx:
            fail('旋屏图标描边没改到（应为 0.6）')
        log('旋屏图标：描边 0.6（原 0.8）')


def apply_top_transparent():
    """左上片名/分辨率、右上时间行/网速：去掉半透明底板，只留文字。"""
    ids = ['tv_info_name1', 'tv_videosize', 'tv_screen_display', 'tv_play_load_net_speed_right_top']
    path = jp(LAYOUT)
    tree = ET.parse(path)
    root = tree.getroot()
    n = 0
    for sid in ids:
        v = find_id(root, sid)
        if v is None:
            fail('透明化锚点丢失：' + sid)
        if v.get(A + 'background') != '@null':
            v.set(A + 'background', '@null')
            n += 1
    if n:
        tree.write(path, encoding='utf-8', xml_declaration=True)
    root2 = ET.parse(path).getroot()
    for sid in ids:
        v = find_id(root2, sid)
        if v.get(A + 'background') != '@null':
            fail('透明化没生效：' + sid)
    log('顶部透明：%d 处去掉半透明底板（片名/分辨率/时间行/网速），只剩白字' % len(ids))




def apply_danmu_alpha():
    """弹幕透明度下限从 10% 放宽到 0%（彻底看不见，但仍算开启）"""
    h = jp('app/src/main/java/com/github/tvbox/osc/util/DanmuHelper.java')
    if not os.path.isfile(h):
        fail('找不到 DanmuHelper.java')
    t = read_text(h)
    changed = False
    old = 'Hawk.put(HawkConfig.DANMU_ALPHA, Math.max(0.1f, Math.min(alpha, 1.0f)));'
    if old in t:
        t = t.replace(old, 'Hawk.put(HawkConfig.DANMU_ALPHA, Math.max(0f, Math.min(alpha, 1.0f)));', 1)
        write_text(h, t)
        changed = True
    elif 'Math.max(0f,' not in t:
        fail('锚点丢失：DanmuHelper.setAlpha')

    d = jp('app/src/main/java/com/github/tvbox/osc/ui/dialog/DanmuSettingDialog.java')
    if not os.path.isfile(d):
        fail('找不到 DanmuSettingDialog.java')
    dt = read_text(d)
    old2 = '            if (alpha.get() <= 10) return;'
    if old2 in dt:
        dt = dt.replace(old2, '            if (alpha.get() <= 0) return;', 1)
        write_text(d, dt)
        changed = True
    elif 'alpha.get() <= 0)' not in dt:
        fail('锚点丢失：透明度减档下限')
    if changed:
        log('弹幕透明度：下限 10% -> 0%（0% 时彻底不可见）')
    else:
        log('  = 弹幕透明度下限已放宽，跳过')


def apply_danmu_doubletap():
    """弹幕按钮：双击 = 持久关闭；开启时图标左下角带小对号"""
    NL = chr(10)
    v = read_text(jp(VOD))
    # 幂等：字段 метода 都已写过就整体跳过（否则第二次跑会拿旧锚点去找不到）
    if 'tkDanmuClickTs' in v and 'updateDanmuBtn' in v and 'tkDanmuSingleClick' in v:
        log('  = 弹幕双击已装好，跳过')
        return

    field = ("    private long tkDanmuClickTs = 0L;" + NL + NL +
             "    private final Runnable tkDanmuSingleClick = new Runnable() {" + NL +
             "        @Override" + NL +
             "        public void run() {" + NL +
             "            tkDanmuClickTs = 0L;" + NL +
             "            if (mDanmuSettingBtn == null) return;" + NL +
             "            if (!DanmuHelper.isOpen()) {" + NL +
             "                DanmuHelper.setOpen(true);" + NL +
             "                updateDanmuBtn();" + NL +
             "                try {" + NL +
             "                    org.greenrobot.eventbus.EventBus.getDefault().post(new com.github.tvbox.osc.event.RefreshEvent(com.github.tvbox.osc.event.RefreshEvent.TYPE_SET_DANMU_SETTINGS, false));" + NL +
             "                } catch (Throwable ignored) {" + NL +
             "                }" + NL +
             "                Toast.makeText(getContext(), \"弹幕已开启\", Toast.LENGTH_SHORT).show();" + NL +
             "                return;" + NL +
             "            }" + NL +
             "            if (listener != null) listener.showDanmuSetting();" + NL +
             "        }" + NL +
             "    };" + NL + NL)
    anchor = '    public void updateDanmuBtn() {'
    if anchor not in v:
        fail('锚点丢失：updateDanmuBtn 定义')
    v = v.replace(anchor, field + anchor, 1)

    old_vis = ("    public void updateDanmuBtn() {" + NL +
               "        if (mDanmuSettingBtn == null) return;" + NL +
               "        mDanmuSettingBtn.setVisibility(DanmuHelper.isOpen() ? VISIBLE : GONE);" + NL +
               "        updatePlayLabelVisibility();" + NL +
               "    }")
    new_vis = ("    public void updateDanmuBtn() {" + NL +
               "        if (mDanmuSettingBtn == null) return;" + NL +
               "        boolean isPortraitNow = getResources().getConfiguration().orientation == Configuration.ORIENTATION_PORTRAIT;" + NL +
               "        mDanmuSettingBtn.setVisibility(isPortraitNow ? GONE : VISIBLE);" + NL +
               "        mDanmuSettingBtn.setCompoundDrawablesWithIntrinsicBounds(0, DanmuHelper.isOpen() ? R.drawable.v_danmu_on : R.drawable.v_danmu, 0, 0);" + NL +
               "        mDanmuSettingBtn.setCompoundDrawablePadding(0);" + NL +
               "        mDanmuSettingBtn.setAlpha(DanmuHelper.isOpen() ? 1.0f : 0.45f);" + NL +
               "        updatePlayLabelVisibility();" + NL +
               "    }")
    if old_vis not in v:
        fail('锚点丢失：updateDanmuBtn 主体')
    v = v.replace(old_vis, new_vis, 1)

    old_click = ("        mDanmuSettingBtn.setOnClickListener(new OnClickListener() {" + NL +
                 "            @Override" + NL +
                 "            public void onClick(View view) {" + NL +
                 "                FastClickCheckUtil.check(view);" + NL +
                 "                listener.showDanmuSetting();" + NL +
                 "            }" + NL +
                 "        });")
    new_click = ("        mDanmuSettingBtn.setOnClickListener(new OnClickListener() {" + NL +
                 "            @Override" + NL +
                 "            public void onClick(View view) {" + NL +
                 "                long now = System.currentTimeMillis();" + NL +
                 "                if (now - tkDanmuClickTs < 380) {" + NL +
                 "                    tkDanmuClickTs = 0L;" + NL +
                 "                    mDanmuSettingBtn.removeCallbacks(tkDanmuSingleClick);" + NL +
                 "                    DanmuHelper.setOpen(false);" + NL +
                 "                    updateDanmuBtn();" + NL +
                 "                    try {" + NL +
                 "                        org.greenrobot.eventbus.EventBus.getDefault().post(new com.github.tvbox.osc.event.RefreshEvent(com.github.tvbox.osc.event.RefreshEvent.TYPE_SET_DANMU_SETTINGS, true));" + NL +
                 "                    } catch (Throwable ignored) {" + NL +
                 "                    }" + NL +
                 "                    Toast.makeText(getContext(), \"弹幕已关闭，再点一下即可恢复\", Toast.LENGTH_SHORT).show();" + NL +
                 "                    hideBottom();" + NL +
                 "                    return;" + NL +
                 "                }" + NL +
                 "                tkDanmuClickTs = now;" + NL +
                 "                mDanmuSettingBtn.removeCallbacks(tkDanmuSingleClick);" + NL +
                 "                mDanmuSettingBtn.postDelayed(tkDanmuSingleClick, 380);" + NL +
                 "            }" + NL +
                 "        });")
    if old_click not in v:
        fail('锚点丢失：弹幕按钮点击')
    v = v.replace(old_click, new_click, 1)
    write_text(jp(VOD), v)
    log('弹幕按钮：双击 = 持久关闭；单击 = 设置面板（关着时单击=恢复）；开启时带小对号')


def lint_java_literals():
    """防再犯：多字符 char 字面量（如 '##'）会导致 javac unclosed character literal"""
    import re as _re
    bad = []
    for f in glob.glob(jp('app/src/main/java/com/github/tvbox/osc/**/*.java'), recursive=True):
        txt = read_text(f)
        for i, line in enumerate(txt.split(chr(10)), 1):
            for m in _re.finditer(r"indexOf\\('([^'\\\\]{2,})'\\)", line):
                bad.append('%s:%d %s' % (os.path.basename(f), i, m.group(0)))
    if bad:
        fail('多字符 char 字面量（编译必炸）：' + '; '.join(bad[:5]))
    log('字面量检查通过：无多字符 char')


def apply_single_layout():
    """播放页只留一份控制布局：box_vod_control_view（上游死文件，全工程零引用）及其专属背景一并删除。"""
    root = jp('app/src/main/res')
    box = os.path.join(root, 'layout', 'box_vod_control_view.xml')
    bg = os.path.join(root, 'drawable', 'box_controller_top_bg.xml')
    # 删之前先确认真的没人引用，避免误删
    for dirpath, _, files in os.walk(jp('app/src/main')):
        for fn in files:
            if not fn.endswith(('.java', '.kt', '.xml')):
                continue
            f = os.path.join(dirpath, fn)
            if f == box:
                continue
            try:
                t = read_text(f)
            except Exception:
                continue
            if 'box_vod_control_view' in t:
                fail('box 布局仍被引用，不能删：' + f)
    if os.path.exists(box):
        os.remove(box)
        log('删除重复布局：box_vod_control_view.xml（零引用的上游死文件）')
    if os.path.exists(bg):
        os.remove(bg)
        log('删除其专属背景：box_controller_top_bg.xml')
    left = [f for f in os.listdir(os.path.join(root, 'layout')) if 'vod_control' in f]
    if left != ['player_vod_control_view.xml']:
        fail('播放控制布局没有合成一份：%s' % left)
    log('播放控制布局现在只有一份：player_vod_control_view.xml')


def apply_app_name():
    """把 APP_NAME 写进 values/strings.xml 的 app_name（桌面图标名 + 任务列表名）。"""
    p = jp(SRC, 'app/src/main/res/values/strings.xml')
    if not os.path.isfile(p):
        print('  ! 跳过应用名：未找到 values/strings.xml')
        return
    safe = APP_NAME.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
    want = '<string name="app_name">%s</string>' % safe
    src = read_text(p)
    m = re.search(r'<string name="app_name">[^<]*</string>', src)
    if m:
        if m.group(0) == want:
            print('  + 应用名已是 %s，无需修改' % APP_NAME)
            return
        src = src[:m.start()] + want + src[m.end():]
    else:
        if '</resources>' not in src:
            raise RuntimeError('strings.xml 里找不到 app_name，也没有 </resources>')
        src = src.replace('</resources>', '    %s\n</resources>' % want, 1)
    write_text(p, src)
    if want not in read_text(p):
        raise RuntimeError('应用名写入失败')
    print('  + 应用名：%s（桌面显示 + 最近任务）' % APP_NAME)


def apply_aspect_refresh():
    """首次进播放页画面比例不对、退出重进才正常（U107 补刷）。

    成因：起播瞬间视频宽高/SAR 还没就绪，渲染层先按默认比例量了一次；
          第二次进入时这些值已就绪，所以「重进就好」。
    做法：① 渲染层在拿到尺寸后做有限次补刷（4 次，约 1.3 秒内结束，绝不常驻）；
          ② IJK 首帧回调里 SAR 常是 0，折算不出来 —— 900ms 后按真实 SAR 再报一次差量。
    只碰「量多大、按什么比例量」，不碰解码、不碰播放内核、不改用户选择的画面比例。"""
    L = chr(10)
    VV = 'player/src/main/java/xyz/doikki/videoplayer/player/VideoView.java'
    IJ = 'player/src/main/java/xyz/doikki/videoplayer/ijk/IjkPlayer.java'

    # ---- ① VideoView：有限次补刷 ----
    p = jp(VV)
    t = read_text(p)
    if 'tkAspectRefresh' in t:
        log('   = 比例补刷（VideoView）已存在，跳过')
    else:
        a = '    protected int[] mVideoSize = {0, 0};'
        if t.count(a) != 1:
            fail('比例补刷锚点丢失：mVideoSize 字段')
        fields = (
            a + L
            + '    // tkAspect：起播时宽高/SAR 晚到，渲染层先按默认比例量了一次，' + L
            + '    // 表现就是首次进播放页画面被拉扁/拉伸，退出重进才正常。这里做有限次补刷（4 次约 1.3 秒）。' + L
            + '    private int tkAspectRetry = 0;' + L
            + '    private final Runnable tkAspectTask = new Runnable() {' + L
            + '        @Override' + L
            + '        public void run() {' + L
            + '            try {' + L
            + '                if (mRenderView != null && mVideoSize[0] > 0 && mVideoSize[1] > 0) {' + L
            + '                    mRenderView.setScaleType(mCurrentScreenScaleType);' + L
            + '                    mRenderView.setVideoSize(mVideoSize[0], mVideoSize[1]);' + L
            + '                }' + L
            + '            } catch (Throwable ignored) {' + L
            + '            }' + L
            + '            if (++tkAspectRetry < 4) {' + L
            + '                try {' + L
            + '                    mPlayerContainer.postDelayed(this, 320);' + L
            + '                } catch (Throwable ignored) {' + L
            + '                }' + L
            + '            }' + L
            + '        }' + L
            + '    };' + L + L
            + '    private void tkAspectRefresh() {' + L
            + '        try {' + L
            + '            tkAspectRetry = 0;' + L
            + '            mPlayerContainer.removeCallbacks(tkAspectTask);' + L
            + '            mPlayerContainer.post(tkAspectTask);' + L
            + '        } catch (Throwable ignored) {' + L
            + '        }' + L
            + '    }' + L + L
            + '    private void tkAspectStop() {' + L
            + '        try {' + L
            + '            mPlayerContainer.removeCallbacks(tkAspectTask);' + L
            + '        } catch (Throwable ignored) {' + L
            + '        }' + L
            + '    }')
        t = t.replace(a, fields, 1)

        b = ('        if (mRenderView != null) {' + L
             + '            mRenderView.setScaleType(mCurrentScreenScaleType);' + L
             + '            mRenderView.setVideoSize(videoWidth, videoHeight);' + L
             + '        }' + L
             + '    }')
        if t.count(b) != 1:
            fail('比例补刷锚点丢失：onVideoSizeChanged 尾部')
        t = t.replace(b, ('        if (mRenderView != null) {' + L
                          + '            mRenderView.setScaleType(mCurrentScreenScaleType);' + L
                          + '            mRenderView.setVideoSize(videoWidth, videoHeight);' + L
                          + '        }' + L
                          + '        tkAspectRefresh();' + L
                          + '    }'), 1)

        c = ('    public void start() {' + L
             + '        if (isInIdleState()' + L
             + '                || isInStartAbortState()) {' + L
             + '            startPlay();' + L
             + '        } else if (isInPlaybackState()) {' + L
             + '            startInPlaybackState();' + L
             + '        }' + L
             + '    }')
        if t.count(c) != 1:
            fail('比例补刷锚点丢失：start')
        t = t.replace(c, ('    public void start() {' + L
                          + '        if (isInIdleState()' + L
                          + '                || isInStartAbortState()) {' + L
                          + '            startPlay();' + L
                          + '        } else if (isInPlaybackState()) {' + L
                          + '            startInPlaybackState();' + L
                          + '        }' + L
                          + '        tkAspectRefresh();' + L
                          + '    }'), 1)

        d = ('    public void release() {' + L
             + '        if (!isInIdleState()) {')
        if t.count(d) != 1:
            fail('比例补刷锚点丢失：release')
        t = t.replace(d, ('    public void release() {' + L
                          + '        tkAspectStop();' + L
                          + '        if (!isInIdleState()) {'), 1)
        write_text(p, t)
        log('   + VideoView：起播/尺寸变化后补刷 4 次，release 时取消')

    # ---- ② IjkPlayer：SAR 晚到再报一次差量 ----
    p = jp(IJ)
    t = read_text(p)
    if 'tkRecheckSize' in t:
        log('   = SAR 复报（IjkPlayer）已存在，跳过')
    else:
        a = '    private int mBufferedPercent;'
        if t.count(a) != 1:
            fail('SAR 复报锚点丢失：mBufferedPercent 字段')
        t = t.replace(a, a + L
                      + '    // tkAspect：首帧回调里 getVideoSarNum() 常常还是 0，折算不出真实宽高比，' + L
                      + '    // 900ms 后按真实 SAR 再报一次；尺寸没变化就不重复上报，避免反复重排。' + L
                      + '    private final android.os.Handler tkSarHandler = new android.os.Handler(android.os.Looper.getMainLooper());' + L
                      + '    private Runnable tkSarTask;' + L
                      + '    private int tkLastW = 0;' + L
                      + '    private int tkLastH = 0;' + L
                      + '' + L
                      + '    private void tkRecheckSize(final IMediaPlayer mp) {' + L
                      + '        if (mp == null) return;' + L
                      + '        try {' + L
                      + '            if (tkSarTask != null) tkSarHandler.removeCallbacks(tkSarTask);' + L
                      + '        } catch (Throwable ignored) {' + L
                      + '        }' + L
                      + '        tkSarTask = new Runnable() {' + L
                      + '            @Override' + L
                      + '            public void run() {' + L
                      + '                try {' + L
                      + '                    int w = mp.getVideoWidth();' + L
                      + '                    int h = mp.getVideoHeight();' + L
                      + '                    if (w <= 0 || h <= 0) return;' + L
                      + '                    int sn = mp.getVideoSarNum();' + L
                      + '                    int sd = mp.getVideoSarDen();' + L
                      + '                    int tw = w;' + L
                      + '                    if (sn > 0 && sd > 0 && sn != sd) {' + L
                      + '                        int fw = (int) ((long) w * sn / sd);' + L
                      + '                        if (fw > 0 && fw <= w * 4) tw = fw;' + L
                      + '                    }' + L
                      + '                    if (tw == tkLastW && h == tkLastH) return;' + L
                      + '                    tkLastW = tw;' + L
                      + '                    tkLastH = h;' + L
                      + '                    if (mPlayerEventListener != null) mPlayerEventListener.onVideoSizeChanged(tw, h);' + L
                      + '                } catch (Throwable ignored) {' + L
                      + '                }' + L
                      + '            }' + L
                      + '        };' + L
                      + '        tkSarHandler.postDelayed(tkSarTask, 900);' + L
                      + '    }', 1)

        f = ('        if (videoWidth != 0 && videoHeight != 0) {' + L
             + '            mPlayerEventListener.onVideoSizeChanged(videoWidth, videoHeight);' + L
             + '        }')
        if t.count(f) != 1:
            fail('SAR 复报锚点丢失：IjkPlayer 尺寸上报')
        t = t.replace(f, ('        if (videoWidth != 0 && videoHeight != 0) {' + L
                          + '            tkLastW = videoWidth;' + L
                          + '            tkLastH = videoHeight;' + L
                          + '            mPlayerEventListener.onVideoSizeChanged(videoWidth, videoHeight);' + L
                          + '        }' + L
                          + '        tkRecheckSize(mp);'), 1)

        g = ('    public void release() {' + L
             + '        mMediaPlayer.setOnErrorListener(null);')
        if t.count(g) != 1:
            fail('SAR 复报锚点丢失：IjkPlayer.release')
        t = t.replace(g, ('    public void release() {' + L
                          + '        try {' + L
                          + '            tkSarHandler.removeCallbacksAndMessages(null);' + L
                          + '        } catch (Throwable ignored) {' + L
                          + '        }' + L
                          + '        mMediaPlayer.setOnErrorListener(null);'), 1)
        write_text(p, t)
        log('   + IjkPlayer：900ms 后按真实 SAR 再报一次（尺寸不变则不重复）')

    log('画面比例：起播补刷 + SAR 复报已就位')

def apply_render_fix():
    """画面被拉扁的两处上游 bug（只改比例换算，不碰解码、不碰播放内核）。

    22-1 MeasureHelper 的「填充」档：
         width = widthMeasureSpec / height = heightMeasureSpec
         MeasureSpec 不是尺寸，是打包了模式位的 int（EXACTLY 下约 10.7 亿 + 真实尺寸）。
         直接丢给 setMeasuredDimension，画面会被算到天文数字再被父容器裁掉。
         上面已经把等比尺寸算好了，这两行本来就该是空的。

    22-2 EXO / IJK 上报视频宽高时把像素宽高比丢了：
         anamorphic 片源（老剧、录播、部分 m3u8 很常见）是 1440×1080 存、
         1.333 像素比、应该显示成 1920×1080。裸报编码宽，渲染层拿到错的宽高比，
         再按等比一算，画面必然被拉宽（也就是"扁"）。
    """
    L = chr(10)
    MH = 'player/src/main/java/xyz/doikki/videoplayer/render/MeasureHelper.java'
    EXO = 'player/src/main/java/xyz/doikki/videoplayer/exo/ExoMediaPlayer.java'
    IJK = 'player/src/main/java/xyz/doikki/videoplayer/ijk/IjkPlayer.java'

    # ---- 22-1 「填充」档（随主开关）----
    p = jp(MH)
    t = read_text(p)
    if 'tkRenderFixFill' not in t:
        a = ('            case VideoView.SCREEN_SCALE_MATCH_PARENT:' + L
             + '                width = widthMeasureSpec;' + L
             + '                height = heightMeasureSpec;' + L
             + '                break;')
        b = ('            case VideoView.SCREEN_SCALE_MATCH_PARENT:' + L
             + '                /* tkRenderFixFill：上游拿 MeasureSpec 原值当尺寸，这里沿用上面的等比结果 */' + L
             + '                break;')
        if t.count(a) != 1:
            fail('画面比例锚点丢失：MeasureHelper MATCH_PARENT')
        write_text(p, t.replace(a, b, 1))

    # ---- 22-2 IJK 按 SAR 折算（子开关）----
    p = jp(IJK)
    t = read_text(p)
    if 'tkRenderFixIjk' not in t:
        a = ('    public void onVideoSizeChanged(IMediaPlayer mp, int width, int height, int sar_num, int sar_den) {' + L
             + '        int videoWidth = mp.getVideoWidth();' + L
             + '        int videoHeight = mp.getVideoHeight();' + L
             + '        if (videoWidth != 0 && videoHeight != 0) {')
        b = ('    public void onVideoSizeChanged(IMediaPlayer mp, int width, int height, int sar_num, int sar_den) {' + L
             + '        int videoWidth = mp.getVideoWidth();' + L
             + '        int videoHeight = mp.getVideoHeight();' + L
             + '        /* tkRenderFixIjk：按 SAR 折算显示宽（sar 为 0 或相等时不动，折算后超过 4 倍视为异常放弃） */' + L
             + '        if (sar_num > 0 && sar_den > 0 && sar_num != sar_den) {' + L
             + '            int tkW = (int) ((long) videoWidth * sar_num / sar_den);' + L
             + '            if (tkW > 0 && tkW <= videoWidth * 4) videoWidth = tkW;' + L
             + '        }' + L
             + '        if (videoWidth != 0 && videoHeight != 0) {')
        if t.count(a) != 1:
            fail('画面比例锚点丢失：IjkPlayer.onVideoSizeChanged')
        write_text(p, t.replace(a, b, 1))
    log('画面比例：修「填充」档 1 处；IJK 按 SAR 折算已注入')


def apply_scrim_bg():
    """顶部/底部底板。
    OPT_SCRIM_GRADIENT=True：顶栏从上往下、底栏从下往上，两段线性渐变到全透（不带中间色，避免三段渐变中间发灰）；
    False：退回整块均匀半透明 #8C000000。
    只换背景，高度 / padding / 点击 / 自动隐藏动画一律不动。"""
    L = chr(10)
    lay = jp(LAYOUT)
    dr = jp('app/src/main/res/drawable')
    if not os.path.isdir(dr):
        os.makedirs(dr)
    t = read_text(lay)

    import re

    def put_bg(tag, drawable):
        if 'android:background=' in tag:
            return re.sub('android:background="[^"]*"',
                          'android:background="' + drawable + '"', tag, count=1)
        return tag[:-1] + L + '        android:background="' + drawable + '">'

    def gshape(angle, stops):
        items = ''.join(
            '        <item android:offset="' + str(off) + '" android:color="' + col + '" />' + L
            for off, col in stops)
        return ('<?xml version="1.0" encoding="utf-8"?>' + L +
                '<shape xmlns:android="http://schemas.android.com/apk/res/android"' + L +
                '    android:shape="rectangle">' + L +
                '    <gradient android:angle="' + str(angle) + '" android:type="linear">' + L +
                items + '    </gradient>' + L +
                '</shape>')
    # 270=从上往下：顶沿起，往下早点全透（顶部通透、不压片名）；
    # 90=从下往上：底沿起，深色段拉长到一半才变淡（压住下方字幕，按钮/字幕区分开）。
    top_stops = [(0.0, '#8C000000'), (0.4, '#00000000')]
    bottom_stops = [(0.0, '#B4000000'), (0.5, '#4D000000'), (1.0, '#00000000')]
    write_text(os.path.join(dr, 'tk_scrim_top.xml'), gshape(270, top_stops))
    write_text(os.path.join(dr, 'tk_scrim_bottom.xml'), gshape(90, bottom_stops))
    top_bg, bot_bg = '@drawable/tk_scrim_top', '@drawable/tk_scrim_bottom'
    # 1) 底部菜单整条
    m = re.search(r'<LinearLayout[^>]*@\+id/bottom_container[^>]*>', t)
    if not m:
        fail('底板锚点丢失：bottom_container')
    t = t[:m.start()] + put_bg(m.group(0), bot_bg) + t[m.end():]

    # 2) 顶部整条（rootView 下第一个 LinearLayout，装片名/分辨率/时间/网速）
    i = t.find('@+id/rootView')
    if i < 0:
        fail('底板锚点丢失：rootView')
    k = t.find('<LinearLayout', t.find('>', i) + 1)
    e = t.find('>', k) + 1
    if k < 0 or e <= k:
        fail('底板锚点丢失：顶部行容器')
    nt = put_bg(t[k:e], top_bg)
    # 给顶部外层行容器补稳定 id，供控制器随控制栏一起显隐（修隐藏后背板残留）
    if '@+id/tk_top_bar' not in nt:
        nt = nt[:-1] + ' android:id="@+id/tk_top_bar">'
    # 渐变带往下补 40dp 内边距自然延伸，避免渐变太短出硬边；纯色不需要
    if 'android:paddingBottom="40dp"' not in nt:
        nt = nt[:-1] + L + '        android:paddingBottom="40dp">'
    t = t[:k] + nt + t[e:]

    write_text(lay, t)
    log('顶部/底部底板：两段线性渐变（屏幕边 #B4000000 → 全透），顶部延伸 40dp')
def apply_top_bar_visibility():
    """顶部背板残留修复。

    基线隐藏控制栏时只 GONE 左右两个内层容器，挂渐变背板的外层行容器一直 VISIBLE，
    于是文字没了、半透明背板还留在画面上。这里给外层容器绑字段，随 1002/1003 一起显隐，
    并补齐基线漏掉的右容器 mTopRoot2 隐藏。"""
    vp = jp(VOD)
    v = read_text(vp)
    L = chr(10)

    # 1) 字段声明
    if 'LinearLayout mTopBar;' not in v:
        fld = '    LinearLayout mTopRoot2;'
        if fld not in v:
            fail('VodController 锚点丢失：mTopRoot2 字段', 'apply_top_bar_visibility')
        v = v.replace(fld, fld + L + '    LinearLayout mTopBar;', 1)

    # 2) initView 绑定
    bind = '        mTopRoot2 = findViewById(R.id.tv_top_r_container);'
    if 'mTopBar = findViewById(R.id.tk_top_bar);' not in v:
        if bind not in v:
            fail('VodController 锚点丢失：mTopRoot2 绑定', 'apply_top_bar_visibility')
        v = v.replace(bind, bind + L + '        mTopBar = findViewById(R.id.tk_top_bar);', 1)

    # 3) 显示分支 1002：补外层容器 VISIBLE
    show_anchor = '                        mTopRoot2.setVisibility(VISIBLE);'
    if 'mTopBar.setVisibility(VISIBLE);' not in v:
        if show_anchor not in v:
            fail('VodController 锚点丢失：1002 显示分支', 'apply_top_bar_visibility')
        v = v.replace(show_anchor, show_anchor + L + '                        mTopBar.setVisibility(VISIBLE);', 1)

    # 4) 隐藏分支 1003：补右容器 + 外层容器 GONE
    hide_anchor = '                        mTopRoot1.setVisibility(GONE);'
    if 'mTopBar.setVisibility(GONE);' not in v:
        if hide_anchor not in v:
            fail('VodController 锚点丢失：1003 隐藏分支', 'apply_top_bar_visibility')
        v = v.replace(hide_anchor, hide_anchor + L + '                        mTopRoot2.setVisibility(GONE);' + L + '                        mTopBar.setVisibility(GONE);', 1)

    write_text(vp, v)
    log('顶部背板残留修复：外层行容器随控制栏一起显隐，补齐右容器隐藏')


def apply_screen_default():
    """屏显默认关：右上角网速 / 播放时间 / 系统时间出厂不显示，点一下底栏「屏显」才出来。

    上游默认值本来就是 GONE，之前按「默认开」改成了 VISIBLE；现在改回来。
    这里做成幂等：发现历史遗留的 VISIBLE 就退回 GONE，已经是 GONE 就什么都不动。
    换包清零已把 screen_display 加进清单 —— 否则你之前点开的状态会跨版本保留，装完还是「开」。
    """
    vp = jp(VOD)
    t = read_text(vp)
    pats = ('Hawk.get(HawkConfig.SCREEN_DISPLAY,VISIBLE) /* tkScreenOn */',
            'Hawk.get(HawkConfig.SCREEN_DISPLAY, VISIBLE) /* tkScreenOn */',
            'Hawk.get(HawkConfig.SCREEN_DISPLAY,VISIBLE)',
            'Hawk.get(HawkConfig.SCREEN_DISPLAY, VISIBLE)')
    n = 0
    for a in pats:
        c = t.count(a)
        if c:
            t = t.replace(a, 'Hawk.get(HawkConfig.SCREEN_DISPLAY,GONE) /* tkScreenOff：默认关 */')
            n += c
    if n:
        write_text(vp, t)
        log('屏显：%d 处由默认开退回默认关（点「屏显」才显示）' % n)
    else:
        log('屏显：已是默认关（与上游一致，无需改动）')


def apply_danmu_default():
    """弹幕默认关：出厂不显示弹幕条，点底栏「弹幕」才开；用户开过会被 Hawk 记住。

    上游 DanmuHelper 写的是 Hawk.get(HawkConfig.DANMU_OPEN, true)，即默认开。
    换包清零清单里本来就有 danmu_open，所以退回默认值后不会残留旧状态。
    """
    h = jp('app/src/main/java/com/github/tvbox/osc/util/DanmuHelper.java')
    if not os.path.isfile(h):
        fail('找不到 DanmuHelper.java')
    t = read_text(h)
    if 'tkDanmuOff' in t:
        log('  = 弹幕默认已关，跳过')
        return
    a = 'return Hawk.get(HawkConfig.DANMU_OPEN, true);'
    if a not in t:
        fail('弹幕默认锚点丢失：DanmuHelper DANMU_OPEN 默认值不是 true')
    write_text(h, t.replace(a, 'return Hawk.get(HawkConfig.DANMU_OPEN, false); /* tkDanmuOff：默认关 */', 1))
    log('弹幕：出厂默认 DANMU_OPEN true → false')


def apply_ad_switch_final():
    """设置页「去广告」开关 = M3U8_PURIFY，是唯一总开关。
    之前订阅 json 带 rules 时会无条件 BuiltinAdRules.apply()，虽然 isAd() 内部还有开关判断、
    实际不会误杀，但"关了开关却仍在装规则"这件事本身不干净。这里把它也包进开关判断。"""
    ap = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    s = read_text(ap)
    if 'tkAdSwitchFinal' in s:
        log('  = 广告开关已收敛到最终判定，跳过')
        return
    L = chr(10)
    old = ('            BuiltinAdRules.apply();' + L +
           '            com.github.tvbox.osc.util.AdRuleUpdater.loadCache();')
    new = ('            // tkAdSwitchFinal：开关是唯一总开关，关掉就一条规则都不装' + L +
           '            if (Hawk.get(HawkConfig.M3U8_PURIFY, false)) {' + L +
           '                BuiltinAdRules.apply();' + L +
           '                com.github.tvbox.osc.util.AdRuleUpdater.loadCache();' + L +
           '            }')
    if s.count(old) != 1:
        fail('广告开关锚点丢失：ApiConfig 订阅规则分支')
    s = s.replace(old, new, 1)
    write_text(ap, s)
    log('广告开关：订阅规则分支也受 M3U8_PURIFY 控制，关闭时零规则加载')


def audit_cross_ref():
    """交叉体检：布局 ↔ 白名单 ↔ Java 引用 ↔ 资源文件。

    这套检查是吃过亏才加的：曾经删掉 00:00 容器后，底栏两个按钮因为"不在白名单"
    被运行时清理直接删掉，而所有静态检查都是通过的 —— 因为没人检查过这三者一致。
    """
    import glob as _glob
    import re as _re
    res = jp('app/src/main/res')
    vc = read_text(jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java'))
    lay = read_text(jp(LAYOUT))

    root = ET.fromstring(lay.encode('utf-8'))
    group = find_id(root, 'play_btn_group')
    if group is None:
        fail('交叉体检：找不到 play_btn_group')

    kids = []
    for c in list(group):
        i = (c.get(A + 'id') or '').split('/')[-1]
        if i:
            kids.append((i, c.get(A + 'layout_width'), c.get(A + 'layout_height')))

    m = _re.search(r'TK_BTN_OK = \{([^}]*)\}', vc)
    if not m:
        fail('交叉体检：VodController 里没有 TK_BTN_OK 白名单')
    allow = set(x.strip().strip('"') for x in m.group(1).split(',') if x.strip())

    # ① 底栏子树里所有会出现的 id 都必须在白名单里，否则运行时被清理删掉
    #     （上次"整项消失"就是因为白名单漏了 id，而静态检查只看了节点还在不在）
    for e in group.iter():
        i = (e.get(A + 'id') or '').split('/')[-1]
        if not i or e is group:
            continue
        if e.get(A + 'layout_width') == '0dp' or e.get(A + 'layout_height') == '0dp':
            continue                                    # 纯占位项，不显示，不受白名单约束
        if i not in allow:
            fail('交叉体检：底栏里的 %s 不在 tkPurgeButtons 白名单，装机后会被删掉' % i)

    # ② 白名单不能有死项（写了却不存在，说明改了 id 没同步）
    all_ids = set()
    for f in _glob.glob(res + '/layout*/*.xml'):
        all_ids |= set(_re.findall(r'@\+id/(\w+)', read_text(f)))
    for i in sorted(allow):
        if i not in all_ids:
            fail('交叉体检：白名单里的 %s 在任何布局里都不存在' % i)

    # ③ 子项引用的 drawable 必须真存在（透明占位图少一个，盒子高度就少一档）
    have = set()
    for f in _glob.glob(res + '/drawable*/*'):
        have.add(os.path.basename(f).split('.')[0])
    for i, w, _h in kids:
        n = find_id(root, i)
        for k in ('drawableTop', 'drawableBottom', 'drawableLeft', 'drawableRight'):
            v = n.get(A + k) if n is not None else None
            if not v or v.startswith('@android:') or v == '@null':
                continue
            nm = v.split('/')[-1]
            if nm not in have:
                fail('交叉体检：%s 的 %s 指向不存在的图 %s' % (i, k, nm))

    # ④ 同一段 Java 补丁只能注入一次（历史上出现过重复注入，症状是按钮错乱且很难看出来）
    if 'v.setTranslationY(d);' in vc:
        fail('交叉体检：运行时还在平移片头/片尾汉字（会把字顶进时间格并被裁）')
    for mark in ('private void tkKeepScroll(', 'private void tkSetSlotText(',
                 'mPlayerTimeStartBtn.setText("片头");', 'private void tkSelfHeal()'):
        cnt = vc.count(mark)
        if cnt == 0:
            fail('交叉体检：Java 补丁缺失 —— ' + mark)
        if cnt > 1:
            fail('交叉体检：Java 补丁重复注入 %d 次 —— %s' % (cnt, mark))

    # 搜索那两个 Activity 各自只能插一次「每次搜索重读勾选」
    for act in ('FastSearchActivity', 'SearchActivity'):
        ap = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/%s.java' % act)
        if not os.path.isfile(ap):
            fail('交叉体检：找不到 ' + act)
        c = read_text(ap).count('tk勾选重读')
        if c != 1:
            fail('交叉体检：%s 的勾选重读插入 %d 次（应为 1）' % (act, c))

    # ⑤ 底栏每格左右间距必须是同一个值，只有 0dp 占位项允许为 0（否则空隙会露馅）
    gaps = set()
    for c in list(group):
        i = (c.get(A + 'id') or '').split('/')[-1]
        e = c.get(A + 'layout_marginEnd')
        if not i:
            continue
        if c.get(A + 'layout_width') == '0dp' or c.get(A + 'layout_height') == '0dp':
            if e != '0dp':
                fail('交叉体检：占位项 %s 还带着右间距 %s，会撑出双份空隙' % (i, e))
        else:
            gaps.add(e)
    if len(gaps) != 1 or None in gaps:
        fail('交叉体检：底栏间距不统一：%s' % sorted(map(str, gaps)))

    log('交叉体检通过：底栏 %d 格全部在白名单内、图标齐全、补丁各注入一次、间距统一为 %s'
        % (len([1 for i, w, h in kids if w != '0dp']), list(gaps)[0]))


def self_check():
    dax = read_text(jp('app/src/main/java/com/github/tvbox/osc/ui/activity/DetailActivity.java'))
    sh = read_text(jp('app/src/main/java/com/github/tvbox/osc/util/SearchHelper.java'))
    if '勾选表跟现在的源一个都对不上' not in sh:
        fail('搜索源筛选没写入')
    if 'tkForceFullPreview' not in dax or 'windowsPreview = null;' not in dax:
        fail('全屏预览满屏没写入')
    res = jp('app/src/main/res')
    colors = set()
    for f in os.listdir(os.path.join(res, 'values')):
        if f.endswith('.xml'):
            t = read_text(os.path.join(res, 'values', f))
            colors |= set(re.findall(r'<color\s+name="([^"]+)"', t))
    bad = []
    for sub in ('layout', 'drawable'):
        d = os.path.join(res, sub)
        for f in os.listdir(d):
            if not f.endswith('.xml'):
                continue
            t = read_text(os.path.join(d, f))
            for ref in re.findall(r'@color/([A-Za-z0-9_]+)', t):
                if ref not in colors:
                    bad.append('%s/%s -> @color/%s' % (sub, f, ref))
    need = list(ICONS.keys()) + ['htov']
    have = set()
    for sub in ('drawable', 'drawable-xxhdpi'):
        d = os.path.join(res, sub)
        if os.path.isdir(d):
            have |= {f.split('.')[0] for f in os.listdir(d)}
    miss = [n for n in need if n not in have]
    if bad or miss:
        print('  !! 自检失败：颜色缺失 %d 处，图标缺失 %s' % (len(bad), miss))
        for b in bad[:8]:
            print('     ' + b)
        fail(1)
    log('自检通过：@color 全部存在，图标 %d 个齐全' % len(need))

    # ---- 产物体检：把"该开的功能是否真的写进了树"逐条验一遍，杜绝静默失效 ----
    fails = []
    man = read_text(jp('app/src/main/AndroidManifest.xml'))
    if '@mipmap/ic_launcher"' not in man:
        fails.append('manifest 的 android:icon 没指向 @mipmap/ic_launcher')
    if '@mipmap/ic_launcher_round' not in man:
        fails.append('manifest 缺 android:roundIcon')
    if not os.path.isfile(jp('app/src/main/res/mipmap-anydpi-v26/ic_launcher.xml')):
        fails.append('缺 mipmap-anydpi-v26/ic_launcher.xml（加减速机图标）')
    fg = read_text(jp('app/src/main/res/drawable/ic_launcher_foreground.xml'))
    if 'android:scaleX="3.32"' not in fg:
        fails.append('启动图标前景 scale 不是 3.32（三角形尺寸被改回去了）')
    for q in ('mdpi', 'hdpi', 'xhdpi', 'xxhdpi', 'xxxhdpi'):
        if not os.path.isfile(jp('app/src/main/res/mipmap-%s/ic_launcher.png' % q)):
            fails.append('缺 mipmap-%s/ic_launcher.png' % q)
    st = read_text(jp('app/src/main/res/values/strings.xml'))
    if ('<string name="app_name">%s</string>' % APP_NAME) not in st:
        fails.append('app_name 不是 %s' % APP_NAME)
    lay = read_text(jp(LAYOUT))
    for rid in ('play_pre', 'play_next', 'play_retry', 'play_refresh', 'play_scale', 'play_speed',
                'play_player', 'play_time_start', 'play_time_end', 'play_time_reset', 'play_cast',
                'landscape_portrait', 'screen_display'):
        if ('@+id/%s"' % rid) not in lay:
            fails.append('播放布局缺 @+id/%s' % rid)
    if 'play_download' in lay:
        fails.append('播放布局里还留着 play_download（底栏下载按钮没删干净）')
    layroot = ET.parse(jp(LAYOUT)).getroot()
    for sid in ('tk_slot_start', 'tk_slot_end'):
        if ('@+id/%s"' % sid) not in lay:
            fails.append('片头/片尾 缺上格时间节点 %s' % sid)
    for tid in ('play_time_start', 'play_time_end'):
        v = find_id(layroot, tid)
        if v is None:
            fails.append('播放布局缺 %s' % tid)
            continue
        for par in layroot.iter():
            if par is not v and par.tag != layroot.tag and find_id(par, tid) is not None and par.tag == 'FrameLayout':
                fails.append('%s 还被包在 FrameLayout 里（应直接与「重置」同排）' % tid)
                break
    vc = read_text(jp(VOD))
    for kw in ('tkSelfHeal();', 'tkStopHeal();'):
        if kw not in vc:
            fails.append('VodController 缺 %s（自愈兜底失效或未清理）' % kw)
    if 'android.permission.WAKE_LOCK' not in man:
        fails.append('manifest 缺 WAKE_LOCK（下载会因息屏断流）')
    pf = read_text(jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java'))
    if 'tkShowDownloadDialog()' not in pf:
        fails.append('PlayFragment 缺 tkShowDownloadDialog()（下载入口没了）')
    dlp = jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloader.java')
    if not os.path.isfile(dlp):
        fails.append('TkDownloader.java 未生成')
    else:
        t = read_text(dlp)
        for kw in ('public static void enqueue', 'downloadM3u8', 'AES/CBC', 'getBytesRetry', 'wlOn', 'refreshBucket()'):
            if kw not in t:
                fails.append('TkDownloader 缺 %s' % kw)
    dc = jp('app/src/main/java/com/github/tvbox/osc/util/TkDownloadCenter.java')
    if os.path.isfile(dc):
        t2 = read_text(dc)
        for kw in ('onViewDetachedFromWindow', 'removeCallbacks'):
            if kw not in t2:
                fails.append('TkDownloadCenter 缺 %s（轮询未在页面关闭时停止，存在泄漏）' % kw)
    memo = jp('app/src/main/java/com/github/tvbox/osc/util/TkUrlMemo.java')
    if os.path.isfile(memo):
        t3 = read_text(memo)
        for kw in ('MEMO_MAX', 'Hawk.delete'):
            if kw not in t3:
                fails.append('TkUrlMemo 缺 %s（记录只增不删，Hawk 会膨胀）' % kw)
    msf = read_text(jp('app/src/main/res/layout/fragment_model.xml'))
    for rid in ('llDownloadDir', 'tvDownloadDir'):
        if ('@+id/%s"' % rid) not in msf:
            fails.append('设置页缺下载位置条目 %s' % rid)
    mfj = read_text(jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/ModelSettingFragment.java'))
    for kw in ('R.id.llDownloadDir', 'HawkConfig.DOWNLOAD_DIR', 'TkDownloader.refreshBucket()'):
        if kw not in mfj:
            fails.append('设置页 Fragment 缺下载位置绑定：%s' % kw)
    if 'android.permission.REQUEST_INSTALL_PACKAGES' not in man:
        fails.append('manifest 缺 REQUEST_INSTALL_PACKAGES（无法安装更新包）')
    up = jp('app/src/main/java/com/github/tvbox/osc/util/TkUpdater.java')
    if not os.path.isfile(up):
        fails.append('TkUpdater.java 未生成')
    else:
        t = read_text(up)
        for kw in ('public static void check', 'startDownload', 'install(', 'FileProvider', 'ACTION_VIEW', 'isAlive', 'URL_MAIN', 'URL_BACKUP', 'NEW_CODE'):
            if kw not in t:
                fails.append('TkUpdater 缺 %s' % kw)
    ab = read_text(jp('app/src/main/res/layout/dialog_about.xml'))
    if 'tkAboutUpdate' not in ab:
        fails.append('关于布局缺 tkAboutUpdate（检查更新入口没了）')
    ad = read_text(jp('app/src/main/java/com/github/tvbox/osc/ui/dialog/AboutDialog.java'))
    if 'tkBindUpdate' not in ad:
        fails.append('AboutDialog 缺 tkBindUpdate（更新点击没绑定）')
    if 'tkFastStartIjk' not in read_text(jp('app/src/main/java/com/github/tvbox/osc/player/IjkMediaPlayer.java')):
        fails.append('IJK 缺起播探测收紧（tkFastStartIjk）')
    if 'SWITCH_LINE_PLAY_TIMEOUT_MS = 15 * 1000L' not in read_text(jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')):
        fails.append('起播兜底仍是 22s（未改 15s）')
    if fails:
        print('  !! 产物体检不通过 %d 项：' % len(fails))
        for f in fails[:20]:
            print('     - ' + f)
        fail(1)
    log('产物体检通过：启动图标 / 应用名 / 底栏结构 / 自愈链 / 下载入口 全部就位')


# ---------------------------------------------------------------- 入口
STEP_STATS = []


def _snap():
    """记录 java/res/manifest 的（大小, mtime），用来判定每一步到底动了什么。"""
    d = {}
    # player 模块必须一起扫：画面比例那套补丁改的是 player/src/main/java，
    # 漏扫时日志会报「改 0」，看起来像没生效（实际改了）。
    for root in ('app/src/main/java', 'app/src/main/res', 'app/src/main/AndroidManifest.xml',
                 'player/src/main/java', 'player/src/main/res', 'app/build.gradle'):
        p = jp(root)
        if os.path.isfile(p):
            try:
                st = os.stat(p)
                d[p] = (st.st_size, st.st_mtime_ns)
            except OSError:
                pass
            continue
        for dp, _dns, fs in os.walk(p):
            for f in fs:
                fp = os.path.join(dp, f)
                try:
                    st = os.stat(fp)
                except OSError:
                    continue
                d[fp] = (st.st_size, st.st_mtime_ns)
    return d


# ================================================================ U78 四项
# ① versionCode 日期化（覆盖安装不再被"同版本号/降级"卡住）
# ② 关于对话框显示真实构建版本
# ③ 闪退留痕（写 files/tk_crash.txt，关于对话框里能看）
# ④ 详情页按钮行 6 格等分父宽（修「下载」粉底右侧被裁）

TK_CRASH_JAVA = r'''package com.github.tvbox.osc.util;

import android.content.Context;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileInputStream;
import java.io.FileOutputStream;
import java.text.SimpleDateFormat;
import java.util.Date;
import java.util.Locale;

/**
 * tk：闪退留痕。把未捕获异常（时间 / 版本 / 线程 / 异常 / 前 12 层栈）写进 files/tk_crash.txt，
 * 然后把异常交回系统原处理器——不吞崩溃，该崩还是崩，只是留下证据。
 * 关于对话框里能直接看到这份记录，手机 / 电视上不用 logcat 也能说清是哪一层崩的。
 */
public class TkCrash implements Thread.UncaughtExceptionHandler {
    private static final String FN = "tk_crash.txt";
    private static Thread.UncaughtExceptionHandler sPrev;
    private static boolean sInstalled = false;
    private final Context ctx;

    private TkCrash(Context c) {
        ctx = c;
    }

    public static void install(Context c) {
        if (sInstalled || c == null) return;
        sInstalled = true;
        try {
            sPrev = Thread.getDefaultUncaughtExceptionHandler();
            Context a = c.getApplicationContext();
            Thread.setDefaultUncaughtExceptionHandler(new TkCrash(a == null ? c : a));
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void uncaughtException(Thread th, Throwable ex) {
        try {
            save(th, ex);
        } catch (Throwable ignored) {
        }
        if (sPrev != null) {
            sPrev.uncaughtException(th, ex);
        }
    }

    private void save(Thread th, Throwable ex) {
        StringBuilder sb = new StringBuilder();
        String ver = "";
        try {
            ver = ctx.getPackageManager().getPackageInfo(ctx.getPackageName(), 0).versionName;
        } catch (Throwable ignored) {
        }
        sb.append("时间 ").append(new SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(new Date()))
          .append(" · 版本 ").append(ver == null ? "" : ver)
          .append(" · ").append(th == null ? "?" : th.getName()).append("\n");
        sb.append("异常 ").append(ex.getClass().getName()).append(": ").append(ex.getMessage()).append("\n");
        StackTraceElement[] st = ex.getStackTrace();
        if (st != null) {
            for (int i = 0; i < st.length && i < 12; i++) {
                sb.append("  at ").append(st[i].toString()).append("\n");
            }
        }
        Throwable c = ex.getCause();
        int guard = 0;
        while (c != null && guard < 3) {
            sb.append("原因 ").append(c.getClass().getName()).append(": ").append(c.getMessage()).append("\n");
            c = c.getCause();
            guard++;
        }
        String s = sb.toString();
        if (s.length() > 3000) s = s.substring(0, 3000);
        FileOutputStream fos = null;
        try {
            fos = new FileOutputStream(new File(ctx.getFilesDir(), FN), false);
            fos.write(s.getBytes("UTF-8"));
            fos.flush();
        } catch (Throwable ignored) {
        } finally {
            if (fos != null) {
                try {
                    fos.close();
                } catch (Throwable ignored) {
                }
            }
        }
    }

    /** 读上次崩溃记录（只取前 8 行 / 1200 字），没有就返回空串。 */
    public static String read(Context c) {
        try {
            File f = new File(c.getFilesDir(), FN);
            if (!f.exists() || f.length() <= 0) return "";
            FileInputStream in = new FileInputStream(f);
            ByteArrayOutputStream bo = new ByteArrayOutputStream();
            byte[] b = new byte[1024];
            int n;
            while ((n = in.read(b)) > 0) bo.write(b, 0, n);
            in.close();
            // 关于对话框里只放「摘要」：首行(时间/版本/线程) + 异常行 + 前 3 层栈，
            // 太长会把关于页顶出屏幕；完整记录留在文件里。
            String[] lines = bo.toString("UTF-8").split("\n");
            StringBuilder out = new StringBuilder();
            int at = 0;
            int keep = 0;
            for (int i = 0; i < lines.length && keep < 5; i++) {
                String ln = lines[i];
                boolean isAt = ln.startsWith("  at ");
                if (isAt) {
                    if (at >= 3) continue;
                    at++;
                } else if (i > 1) {
                    if (ln.startsWith("原因 ")) {
                        // 原因行照收（最常见的崩溃根因就在这里）
                    } else {
                        continue;
                    }
                }
                if (ln.length() > 46) ln = ln.substring(0, 46) + "…";
                if (keep > 0) out.append("\n");
                out.append(ln);
                keep++;
            }
            return out.toString();
        } catch (Throwable ignored) {
            return "";
        }
    }
}
'''


MEDIA3_VER = '1.8.0'
MEDIA3_FFMPEG = '1.8.0+1'

_M3_DEPS_OLD = (
    '    api "com.google.android.exoplayer:exoplayer-core:2.19.1"\n'
    '    api "org.jellyfin.exoplayer:exoplayer-ffmpeg-extension:2.19.1+1"\n'
    '    api "com.google.android.exoplayer:exoplayer-ui:2.19.1"\n'
    '    api "com.google.android.exoplayer:exoplayer-dash:2.19.1"\n'
    '    api "com.google.android.exoplayer:exoplayer-hls:2.19.1"\n'
    '    api "com.google.android.exoplayer:exoplayer-rtsp:2.19.1"\n'
    '    api "com.google.android.exoplayer:exoplayer-datasource:2.19.1"\n'
    '    api "com.google.android.exoplayer:extension-rtmp:2.19.1"'
)

_M3_DEPS_NEW = (
    '    api "androidx.media3:media3-exoplayer:%s"\n'
    '    api "org.jellyfin.media3:media3-ffmpeg-decoder:%s"\n'
    '    api "androidx.media3:media3-ui:%s"\n'
    '    api "androidx.media3:media3-exoplayer-dash:%s"\n'
    '    api "androidx.media3:media3-exoplayer-hls:%s"\n'
    '    api "androidx.media3:media3-exoplayer-rtsp:%s"\n'
    '    api "androidx.media3:media3-datasource:%s"\n'
    '    api "androidx.media3:media3-datasource-rtmp:%s"'
) % ((MEDIA3_VER, MEDIA3_FFMPEG) + (MEDIA3_VER,) * 6)

# 旧包名后缀 → 新全限定名。顺序在运行期按长度倒序，避免 source.* 抢先命中 source.hls.*
_M3_PKG_MAP = [
    ('C', 'androidx.media3.common.C'),
    ('PlaybackException', 'androidx.media3.common.PlaybackException'),
    ('PlaybackParameters', 'androidx.media3.common.PlaybackParameters'),
    ('Format', 'androidx.media3.common.Format'),
    ('ParserException', 'androidx.media3.common.ParserException'),
    ('MediaItem', 'androidx.media3.common.MediaItem'),
    ('Player', 'androidx.media3.common.Player'),
    ('Tracks', 'androidx.media3.common.Tracks'),
    ('RenderersFactory', 'androidx.media3.exoplayer.RenderersFactory'),
    ('Renderer', 'androidx.media3.exoplayer.Renderer'),
    ('LoadControl', 'androidx.media3.exoplayer.LoadControl'),
    ('DefaultLoadControl', 'androidx.media3.exoplayer.DefaultLoadControl'),
    ('DefaultRenderersFactory', 'androidx.media3.exoplayer.DefaultRenderersFactory'),
    ('SimpleExoPlayer', 'androidx.media3.exoplayer.ExoPlayer'),
    ('video.VideoSize', 'androidx.media3.common.VideoSize'),
    ('text.CueGroup', 'androidx.media3.common.text.CueGroup'),
    ('text.Cue', 'androidx.media3.common.text.Cue'),
    ('text.TextOutput', 'androidx.media3.exoplayer.text.TextOutput'),
    ('util.UriUtil', 'androidx.media3.common.util.UriUtil'),
    ('util.Util', 'androidx.media3.common.util.Util'),
    ('util.TimestampAdjuster', 'androidx.media3.common.util.TimestampAdjuster'),
    ('util.MimeTypes', 'androidx.media3.common.util.MimeTypes'),
    ('util.Assertions', 'androidx.media3.common.util.Assertions'),
    ('util.Clock', 'androidx.media3.common.util.Clock'),
    ('util.EventLogger', 'androidx.media3.exoplayer.util.EventLogger'),
    ('extractor.ExtractorOutput', 'androidx.media3.extractor.ExtractorOutput'),
    ('extractor.ExtractorInput', 'androidx.media3.extractor.ExtractorInput'),
    ('decoder.DecoderCounters', 'androidx.media3.exoplayer.DecoderCounters'),
    ('database.ExoDatabaseProvider', 'androidx.media3.database.StandaloneDatabaseProvider'),
    ('analytics.DefaultAnalyticsCollector', 'androidx.media3.exoplayer.analytics.DefaultAnalyticsCollector'),
    ('analytics.PlayerId', 'androidx.media3.exoplayer.analytics.PlayerId'),
    ('trackselection.MappingTrackSelector', 'androidx.media3.exoplayer.trackselection.MappingTrackSelector'),
    ('trackselection.DefaultTrackSelector', 'androidx.media3.exoplayer.trackselection.DefaultTrackSelector'),
    ('trackselection.TrackSelector', 'androidx.media3.exoplayer.trackselection.TrackSelector'),
    ('source.MediaSource', 'androidx.media3.exoplayer.source.MediaSource'),
    ('source.TrackGroupArray', 'androidx.media3.exoplayer.source.TrackGroupArray'),
    ('source.TrackGroup', 'androidx.media3.common.TrackGroup'),
    ('source.ProgressiveMediaSource', 'androidx.media3.exoplayer.source.ProgressiveMediaSource'),
    ('source.DefaultMediaSourceFactory', 'androidx.media3.exoplayer.source.DefaultMediaSourceFactory'),
    ('source.rtsp.RtspMediaSource', 'androidx.media3.exoplayer.rtsp.RtspMediaSource'),
    ('source.dash.DashMediaSource', 'androidx.media3.exoplayer.dash.DashMediaSource'),
    ('source.hls.HlsMediaSource', 'androidx.media3.exoplayer.hls.HlsMediaSource'),
    ('source.hls.HlsMediaChunkExtractor', 'androidx.media3.exoplayer.hls.HlsMediaChunkExtractor'),
    ('source.hls.HlsExtractorFactory', 'androidx.media3.exoplayer.hls.HlsExtractorFactory'),
    ('upstream.HttpDataSource', 'androidx.media3.datasource.HttpDataSource'),
    ('upstream.HttpUtil', 'androidx.media3.datasource.HttpUtil'),
    ('upstream.TransferListener', 'androidx.media3.datasource.TransferListener'),
    ('upstream.DefaultBandwidthMeter', 'androidx.media3.exoplayer.upstream.DefaultBandwidthMeter'),
    ('upstream.DataSourceException', 'androidx.media3.datasource.DataSourceException'),
    ('upstream.DataSource', 'androidx.media3.datasource.DataSource'),
    ('upstream.DataSpec', 'androidx.media3.datasource.DataSpec'),
    ('upstream.BaseDataSource', 'androidx.media3.datasource.BaseDataSource'),
    ('upstream.DefaultDataSourceFactory', 'androidx.media3.datasource.DefaultDataSourceFactory'),
    ('upstream.LoadErrorHandlingPolicy', 'androidx.media3.exoplayer.upstream.LoadErrorHandlingPolicy'),
    ('upstream.DefaultLoadErrorHandlingPolicy', 'androidx.media3.exoplayer.upstream.DefaultLoadErrorHandlingPolicy'),
    ('upstream.cache.SimpleCache', 'androidx.media3.datasource.cache.SimpleCache'),
    ('upstream.cache.LeastRecentlyUsedCacheEvictor', 'androidx.media3.datasource.cache.LeastRecentlyUsedCacheEvictor'),
    ('upstream.cache.CacheDataSource', 'androidx.media3.datasource.cache.CacheDataSource'),
    ('upstream.cache.Cache', 'androidx.media3.datasource.cache.Cache'),
    ('ui.SubtitleView', 'androidx.media3.ui.SubtitleView'),
    ('ext.rtmp.RtmpDataSourceFactory', 'androidx.media3.datasource.rtmp.RtmpDataSourceFactory'),
]


def _m3_aapt2():
    """找一个新版 aapt2：Media3 要 compileSdk 35，AGP 自带的老 aapt2 读不了 35 的资源表。
    优先 ANDROID_HOME/build-tools 下版本号最大的那个。找不到返回空串（交给 AGP 自己处理）。"""
    sdk_list = [os.environ.get('ANDROID_HOME') or '', os.environ.get('ANDROID_SDK_ROOT') or '',
                '/usr/local/lib/android/sdk', os.path.expanduser('~/Android/Sdk'),
                os.path.expanduser('~/android-sdk')]
    cands = []
    for sdk in sdk_list:
        bt = os.path.join(sdk, 'build-tools') if sdk else ''
        if not bt or not os.path.isdir(bt):
            continue
        for d in os.listdir(bt):
            exe = os.path.join(bt, d, 'aapt2')
            if os.path.isfile(exe):
                key = [int(x) for x in re.findall(r'\d+', d)[:3]] or [0]
                cands.append((key, exe))
    if not cands:
        return ''
    cands.sort()
    return cands[-1][1]


def apply_media3_upgrade():
    """U122 内核升级：ExoPlayer 2.19.1 → AndroidX Media3 1.8.0。

    为什么升：com.google.android.exoplayer2 的 2.19.1 是 2.x 末版，官方已停更；
    Media3 是同一套播放器的继任包（换包名 + 持续修 bug），HLS 切片容错、字幕、
    解码、缓冲策略都还在维护。本步做四件事：
      1) 换依赖坐标 + compileSdk 33→35（Media3 1.8 的硬要求）
      2) 全量改包名 com.google.android.exoplayer2.* → androidx.media3.*（不改业务逻辑）
      3) 修 6 处 API 形变：Builder 参数顺序、Rtmp/DefaultDataSource 工厂写法、
         DecoderCounters/MimeTypes 位置、ExoDatabaseProvider 改名
      4) 指定新版 aapt2，避免 AGP 7.2 自带的老 aapt2 读不了 SDK 35 资源表
    代价：Media3 最低 Android 5.0，minSdk 19→21（4.4 老盒子不再支持）。
    """
    # 1) 依赖坐标
    p = jp('player/build.gradle')
    t = read_text(p)
    if 'androidx.media3:media3-exoplayer' in t:
        log('Media3：依赖已是 media3，跳过')
    else:
        if _M3_DEPS_OLD not in t:
            fail('Media3 依赖锚点丢失：player/build.gradle 的 exoplayer 八行', 'apply_media3_upgrade')
        write_text(p, t.replace(_M3_DEPS_OLD, _M3_DEPS_NEW, 1))
        log('Media3：依赖 → media3 %s / jellyfin ffmpeg %s' % (MEDIA3_VER, MEDIA3_FFMPEG))

    # 2) compileSdk 35（app 与 player 必须；pyramid/quickjs 不碰）
    for f in ('app/build.gradle', 'player/build.gradle'):
        fp = jp(f)
        t = read_text(fp)
        if 'compileSdkVersion 35' in t:
            continue
        if 'compileSdkVersion 33' not in t:
            fail('Media3 锚点丢失：%s 里没有 compileSdkVersion 33' % f, 'apply_media3_upgrade')
        write_text(fp, t.replace('compileSdkVersion 33', 'compileSdkVersion 35', 1))
        log('Media3：%s compileSdk 33 → 35' % f)

    # 3) minSdk 19 → 21（Media3 1.8 声明 minSdk 21，19 会在清单合并处直接失败）
    bumped = 0
    for f in ('app/build.gradle', 'player/build.gradle'):
        fp = jp(f)
        t = read_text(fp)
        n = t.count('minSdkVersion 19')
        if n:
            write_text(fp, t.replace('minSdkVersion 19', 'minSdkVersion 21'))
            bumped += n
    log('Media3：minSdk 19 → 21 共 %d 处（4.4 老盒子不再支持）' % bumped)

    # 4) 包名全量迁移
    pkg = sorted([('com.google.android.exoplayer2.' + k, v) for k, v in _M3_PKG_MAP], key=lambda x: -len(x[0]))
    files = 0
    for dp, dns, fns in os.walk(SRC):
        if os.sep + 'build' + os.sep in dp + os.sep:
            continue
        for fn in fns:
            if not (fn.endswith('.java') or fn.endswith('.xml')):
                continue
            fp = os.path.join(dp, fn)
            s = read_text(fp)
            if 'com.google.android.exoplayer2.' not in s:
                continue
            for old, new in pkg:
                s = s.replace(old, new)
            write_text(fp, s)
            files += 1
    log('Media3：包名迁移 %d 个文件（java + 布局 xml）' % files)

    def sub1(rel, old, new, tag):
        fp = jp(rel)
        t = read_text(fp)
        if old not in t:
            if new in t:
                return False
            fail('Media3 形变锚点丢失：%s' % tag, 'apply_media3_upgrade')
        write_text(fp, t.replace(old, new, 1))
        return True

    EMP = 'player/src/main/java/xyz/doikki/videoplayer/exo/ExoMediaPlayer.java'
    EMS = 'player/src/main/java/xyz/doikki/videoplayer/exo/ExoMediaSourceHelper.java'
    APP = 'app/src/main/java/com/github/tvbox/osc/player/ExoPlayer.java'

    # 5-1 SimpleExoPlayer 类型名并入 ExoPlayer
    t = read_text(jp(EMP))
    if 'SimpleExoPlayer' in t:
        write_text(jp(EMP), t.replace('SimpleExoPlayer', 'ExoPlayer'))
        log('Media3：SimpleExoPlayer → ExoPlayer（player 侧）')

    # 5-2 BandwidthMeter 在 media3 挪到了 exoplayer.upstream
    sub1(EMP, 'import androidx.media3.datasource.DefaultBandwidthMeter;',
         'import androidx.media3.exoplayer.upstream.DefaultBandwidthMeter;', 'BandwidthMeter 包名')

    # 5-3 Builder 参数顺序：2.x 是 (…, TrackSelector, MediaSource.Factory, …)，media3 反过来了
    sub1(EMP,
         '                mTrackSelector == null ? mTrackSelector = new DefaultTrackSelector(mAppContext) : mTrackSelector,\n'
         '                new DefaultMediaSourceFactory(mAppContext),',
         '                new DefaultMediaSourceFactory(mAppContext),\n'
         '                mTrackSelector == null ? mTrackSelector = new DefaultTrackSelector(mAppContext) : mTrackSelector,',
         'Builder 参数顺序')

    # 5-4 RTMP 工厂：RtmpDataSourceFactory → RtmpDataSource.Factory
    sub1(EMS, 'import androidx.media3.datasource.rtmp.RtmpDataSourceFactory;',
         'import androidx.media3.datasource.rtmp.RtmpDataSource;', 'Rtmp 导入')
    sub1(EMS, 'new RtmpDataSourceFactory(null)', 'new RtmpDataSource.Factory()', 'Rtmp 构造')

    # 5-5 DefaultDataSourceFactory 在 media3 里改成了 DefaultDataSource.Factory
    sub1(EMS, 'new androidx.media3.datasource.DefaultDataSourceFactory(mAppContext, getHttpDataSourceFactory())',
         'new androidx.media3.datasource.DefaultDataSource.Factory(mAppContext, getHttpDataSourceFactory())',
         'DefaultDataSource 工厂')
    t = read_text(jp(EMS))
    if 'import androidx.media3.datasource.DefaultDataSourceFactory;' in t:
        write_text(jp(EMS), t.replace('import androidx.media3.datasource.DefaultDataSourceFactory;',
                                      'import androidx.media3.datasource.DefaultDataSource;'))

    # 5-6 缓存库 ExoDatabaseProvider → StandaloneDatabaseProvider
    sub1(EMS, 'new ExoDatabaseProvider(', 'new StandaloneDatabaseProvider(', '数据库提供者')

    # 5-7 主工程侧两处类位置变化
    sub1(APP, 'import androidx.media3.decoder.DecoderCounters;',
         'import androidx.media3.exoplayer.DecoderCounters;', 'DecoderCounters 包名')
    sub1(APP, 'import androidx.media3.common.util.MimeTypes;',
         'import androidx.media3.common.MimeTypes;', 'MimeTypes 包名')

    # 6) aapt2 覆盖（SDK 35 资源表必需，否则报 RES_TABLE_TYPE_TYPE entry offsets overlap）
    aapt2 = _m3_aapt2()
    gp = jp('gradle.properties')
    t = read_text(gp) if os.path.isfile(gp) else ''
    keep = [ln for ln in t.splitlines() if not ln.startswith('android.aapt2FromMavenOverride')]
    if aapt2:
        keep.append('android.aapt2FromMavenOverride=' + aapt2)
        log('Media3：aapt2 用 %s' % aapt2)
    else:
        log('Media3：!! 没找到 build-tools 里的 aapt2，SDK 35 资源编译可能失败')
    write_text(gp, '\n'.join(keep).rstrip('\n') + '\n')

    # 7) 收尾：不该再有任何旧包名
    left = []
    for dp, dns, fns in os.walk(SRC):
        if os.sep + 'build' + os.sep in dp + os.sep:
            continue
        for fn in fns:
            if fn.endswith('.java') or fn.endswith('.xml'):
                fp = os.path.join(dp, fn)
                if 'com.google.android.exoplayer2.' in read_text(fp):
                    left.append(fp)
    if left:
        fail('Media3 迁移不干净，仍有旧包名：%s' % '、'.join(os.path.basename(x) for x in left[:5]),
             'apply_media3_upgrade')
    log('Media3：旧包名已清零，内核 = Media3 %s（+ jellyfin ffmpeg %s）' % (MEDIA3_VER, MEDIA3_FFMPEG))


def apply_parse_cache():
    """U125 解析缓存：同一条线路、同一个页面地址，5 分钟内再次解析直接复用上次拿到的播放地址。
    只缓存 type=1（json 解析接口）的成功结果，失败不缓存；超时自动失效。
    省掉的是一次解析请求往返（通常 1~3 秒），换线路/换源时 key 不同，不会串台。"""
    L = chr(10)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkParsePut' in t:
        log('解析缓存：已存在，跳过')
        return

    fields = (
        '    // tkParseCache：解析结果短期缓存（同一片源同一集 5 分钟内不重复请求解析接口）' + L
        + '    private static final long TK_PARSE_TTL = 5 * 60 * 1000L;' + L
        + '    private static final java.util.HashMap<String, String> tkParseCache = new java.util.HashMap<String, String>();' + L
        + '    private static final java.util.HashMap<String, Long> tkParseCacheTs = new java.util.HashMap<String, Long>();' + L + L
        + '    private static String tkParseKey(String pbUrl, String pageUrl) {' + L
        + '        return (pbUrl == null ? "" : pbUrl) + "|" + (pageUrl == null ? "" : pageUrl);' + L
        + '    }' + L + L
        + '    private static String tkParseGet(String key) {' + L
        + '        try {' + L
        + '            Long ts = tkParseCacheTs.get(key);' + L
        + '            if (ts == null) return null;' + L
        + '            if (System.currentTimeMillis() - ts > TK_PARSE_TTL) {' + L
        + '                tkParseCache.remove(key);' + L
        + '                tkParseCacheTs.remove(key);' + L
        + '                return null;' + L
        + '            }' + L
        + '            return tkParseCache.get(key);' + L
        + '        } catch (Throwable e) {' + L
        + '            return null;' + L
        + '        }' + L
        + '    }' + L + L
        + '    private void tkParsePut(ParseBean pb, String pageUrl, String playUrl, HashMap<String, String> headers) {' + L
        + '        try {' + L
        + '            if (pb == null || playUrl == null || playUrl.isEmpty()) return;' + L
        + '            if (!playUrl.startsWith("http")) return; // 相对地址/空壳不入缓存' + L
        + '            org.json.JSONObject h = new org.json.JSONObject();' + L
        + '            if (headers != null) {' + L
        + '                for (String k : headers.keySet()) h.put(k, headers.get(k));' + L
        + '            }' + L
        + '            org.json.JSONObject v = new org.json.JSONObject();' + L
        + '            v.put("u", playUrl);' + L
        + '            v.put("h", h.toString());' + L
        + '            if (tkParseCache.size() > 40) { tkParseCache.clear(); tkParseCacheTs.clear(); }' + L
        + '            String key = tkParseKey(pb.getUrl(), pageUrl);' + L
        + '            tkParseCache.put(key, v.toString());' + L
        + '            tkParseCacheTs.put(key, System.currentTimeMillis());' + L
        + '        } catch (Throwable ignored) {' + L
        + '        }' + L
        + '    }' + L + L
        + '    private HashMap<String, String> tkParseHeaders(String v) {' + L
        + '        try {' + L
        + '            org.json.JSONObject o = new org.json.JSONObject(v);' + L
        + '            return getHeaders(new org.json.JSONObject(o.optString("h", "{}")));' + L
        + '        } catch (Throwable e) {' + L
        + '            return null;' + L
        + '        }' + L
        + '    }' + L + L)
    a = '    private HashMap<String, String> getHeaders(JSONObject object) {'
    if t.count(a) != 1:
        fail('解析缓存锚点丢失：getHeaders', 'apply_parse_cache')
    t = t.replace(a, fields + a, 1)

    hit = (
        '        // tkParseCache：5 分钟内解析过同一个地址 → 直接播，省一次解析请求' + L
        + '        if (pb != null && pb.getType() == 1) {' + L
        + '            String tkKey = tkParseKey(pb.getUrl(), webUrl);' + L
        + '            String tkV = tkParseGet(tkKey);' + L
        + '            if (tkV != null) {' + L
        + '                try {' + L
        + '                    String tkU = new org.json.JSONObject(tkV).optString("u");' + L
        + '                    if (tkU != null && !tkU.isEmpty()) {' + L
        + '                        Toast.makeText(mContext, "解析缓存命中，免等待", Toast.LENGTH_SHORT).show();' + L
        + '                        playUrl(tkU, tkParseHeaders(tkV));' + L
        + '                        return;' + L
        + '                    }' + L
        + '                } catch (Throwable ignored) {' + L
        + '                }' + L
        + '            }' + L
        + '        }' + L)
    a2 = '        stopParse();' + L + '        initParseLoadFound();'
    if t.count(a2) != 1:
        fail('解析缓存锚点丢失：doParse 头部（命中 %d）' % t.count(a2), 'apply_parse_cache')
    t = t.replace(a2, '        stopParse();' + L + hit + '        initParseLoadFound();', 1)

    a3 = ('                                } else {' + L
          + '                                    playUrl(rs.getString("url"), headers);' + L
          + '                                }')
    if t.count(a3) != 1:
        fail('解析缓存锚点丢失：type1 解析成功分支（命中 %d）' % t.count(a3), 'apply_parse_cache')
    n3 = ('                                } else {' + L
          + '                                    tkParsePut(pb, webUrl, rs.getString("url"), headers);' + L
          + '                                    playUrl(rs.getString("url"), headers);' + L
          + '                                }')
    t = t.replace(a3, n3, 1)
    write_text(pf, t)
    log('解析缓存：同地址 5 分钟内直接复用解析结果（只缓存成功、失败不缓存）')

def apply_proguard_cleanup():
    """U126 清 proguard 死规则：内核已迁到 androidx.media3，旧的 com.google.android.exoplayer2
    两条 keep/dontwarn 已无任何类引用（dex 里 0 残留），留着只会误导排障。
    media3 各 aar 自带 consumer 混淆规则（含反射构造的 FfmpegAudioRenderer），这里只留一行 dontwarn 兜底。"""
    L = chr(10)
    pf = jp('app/proguard-rules.pro')
    t = read_text(pf)
    if 'androidx.media3' in t:
        log('proguard 死规则：已处理，跳过')
        return
    old = ('# ExoPlayer' + L
           + '-keep class com.google.android.exoplayer2.** { *; }' + L
           + '-dontwarn com.google.android.exoplayer2.**')
    if t.count(old) != 1:
        fail('proguard 锚点丢失：旧 ExoPlayer keep 规则（命中 %d）' % t.count(old), 'apply_proguard_cleanup')
    new = ('# Media3（内核已升 androidx.media3；media3 各 aar 自带 consumer 混淆规则，' + L
           + '# 反射构造的 FfmpegAudioRenderer 等已由其 proguard.txt 用 keepclassmembers 保住，' + L
           + '# 这里只做警告兜底，不再整包 keep，避免包体变大）' + L
           + '-dontwarn androidx.media3.**')
    t = t.replace(old, new, 1)
    if 'com.google.android.exoplayer2' in t:
        fail('proguard 仍残留旧 exoplayer2 规则', 'apply_proguard_cleanup')
    write_text(pf, t)
    log('proguard 死规则：旧 exoplayer2 keep/dontwarn 已替换为 media3 兜底规则')

TK_ASPECT_CONTROL_PLAYER = r'''package xyz.doikki.videoplayer.player;

/**
 * 自己负责画面比例的内核（MPV 这类在 surface 内部做 letterbox / 拉伸 / 裁剪的）实现该接口。
 * VideoView 检测到它之后就不再按视频宽高缩放视图，而是把宽高和比例档位下发给内核，
 * 由内核在整屏 surface 里自己排版 —— 避免「视图缩放 + 内核缩放」双重作用造成画面偏移、底部被切。
 */
public interface AspectControlPlayer {

    /** 视频真实宽高（解码器报上来的）。 */
    void onAspectSource(int videoWidth, int videoHeight);

    /** 比例档位，取值同 VideoView.SCREEN_SCALE_*。 */
    void onScreenScale(int screenScaleType);
}'''

TK_MPV_KERNEL_PLAYER = r'''package com.github.tvbox.osc.player;

import android.content.Context;
import android.content.res.AssetFileDescriptor;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.view.Surface;
import android.view.SurfaceHolder;

import java.util.Locale;
import java.util.Map;

import dev.jdtech.mpv.MPVLib;
import xyz.doikki.videoplayer.player.AbstractPlayer;
import xyz.doikki.videoplayer.player.AspectControlPlayer;

import com.github.tvbox.osc.util.HawkConfig;
import com.orhanobut.hawk.Hawk;
import xyz.doikki.videoplayer.util.PlayerUtils;

/**
 * MPV（libmpv）播放内核适配层。
 * 用途：补 AV1 软解、DoVi 映射这类 Exo/IJK 覆盖不到的片源，作为第三个可选内核。
 * libmpv 0.5.1 内含 FFmpeg 7.1（dav1d / vvc / libplacebo gpu-next）。
 * 只在 Android 8.0（API 26）以上可用，低版本或库缺失时自动回退 EXO。
 */
public class MpvKernelPlayer extends AbstractPlayer implements MPVLib.EventObserver, AspectControlPlayer {

    private final Context mAppContext;
    private final boolean mLive;          // live mode: minimal cache, avoid 20s delay
    private final Handler mMain = new Handler(Looper.getMainLooper());

    private boolean mInited = false;
    private volatile boolean mReleased = false;
    private volatile boolean mPrepared = false;
    private volatile boolean mPaused = true;
    private volatile boolean mBuffering = false;
    private volatile boolean mCompleted = false;

    private volatile long mDurationMs = 0L;
    private volatile long mPositionMs = 0L;
    private volatile long mCacheMs = 0L;
    private volatile long mSpeedBps = 0L;
    private volatile int mVideoW = 0;
    private volatile int mVideoH = 0;

    private float mSpeed = 1f;
    private boolean mLooping = false;

    private int mScaleType = 0;
    private int mSrcW = 0;
    private int mSrcH = 0;

    /** MPV 内嵌字幕：只取文字交给 APP 字幕层，画面上的字幕由 mpv 关掉。 */
    public interface SubtitleTextListener {
        void onSubtitleText(String text);
    }

    private volatile String mSubText = "";
    private volatile boolean mEmbeddedSub = false;
    private SubtitleTextListener mSubTextListener;

    /** mpv 加载失败时不会给 FILE_LOADED 事件，只靠事件会一直转圈，所以自己看门。 */
    private static final int START_TIMEOUT_MS = 15000;
    private final Runnable mStartTimeout = new Runnable() {
        @Override
        public void run() {
            if (mReleased || !mInited) return;
            if (!mPrepared) postError();
        }
    };

    public MpvKernelPlayer(Context context) {
        this(context, false);
    }

    public MpvKernelPlayer(Context context, boolean live) {
        mAppContext = context.getApplicationContext();
        mLive = live;
    }

    /** 设备是否支持 MPV：API>=26，并且 libmpv.so 真能加载（不靠目录判断，兼容 extractNativeLibs=false 的包）。 */
    private static int sSupported = -1;

    public static boolean isSupported(Context context) {
        if (sSupported >= 0) return sSupported == 1;
        boolean ok = false;
        if (Build.VERSION.SDK_INT >= 26) {
            try {
                System.loadLibrary("mpv");
                ok = true;
            } catch (Throwable t) {
                ok = false;
            }
        }
        sSupported = ok ? 1 : 0;
        return ok;
    }

    private void opt(String key, String value) {
        try {
            MPVLib.setOptionString(key, value);
        } catch (Throwable ignored) {
        }
    }

    private void obs(String name, int format) {
        try {
            MPVLib.observeProperty(name, format);
        } catch (Throwable ignored) {
        }
    }

    // ---------------- 生命周期 ----------------

    @Override
    public void initPlayer() {
        if (mInited) return;
        if (!isSupported(mAppContext)) {
            postError();
            return;
        }
        try {
            MPVLib.create(mAppContext);
            opt("vo", "gpu-next");
            opt("gpu-context", "android");
            String tkCodec = "硬解码";
            try {
                tkCodec = Hawk.get(HawkConfig.IJK_CODEC, "硬解码");
            } catch (Throwable ignored) {
            }
            boolean tkSoft = tkCodec != null && tkCodec.contains("软");
            opt("hwdec", tkSoft ? "no" : "mediacodec");
            opt("hwdec-codecs", "h264,hevc,mpeg4,vp9,av1");
            opt("ao", "audiotrack");
            opt("config", "no");
            opt("terminal", "no");
            opt("idle", "yes");
            opt("keep-open", "no");
            opt("input-default-bindings", "no");
            opt("osc", "no");
            opt("keepaspect", "yes");  // 画面比例由 mpv 自己排版（letterbox/拉伸/裁剪），视图不再缩放
            opt("user-agent", "okhttp/3.15");
            if (mLive) {
                opt("cache", "no");
                opt("demuxer-readahead-secs", "1");
                opt("network-timeout", "10");
            } else {
                opt("cache", "yes");
                opt("cache-secs", "20");
                opt("demuxer-max-bytes", "67108864");
                opt("demuxer-max-back-bytes", "33554432");
                opt("network-timeout", "15");
            }
            opt("audio-pitch-correction", "yes");
            opt("sid", "no");          // 内嵌字幕默认关：外挂字幕由 SubtitleView 单独画，避免两层字幕
            opt("sub-auto", "no");
            opt("volume-max", "100");
            MPVLib.init();
            mInited = true;
            applyScale();

            obs("time-pos", MPVLib.MPV_FORMAT_DOUBLE);
            obs("duration", MPVLib.MPV_FORMAT_DOUBLE);
            obs("demuxer-cache-time", MPVLib.MPV_FORMAT_DOUBLE);
            obs("pause", MPVLib.MPV_FORMAT_FLAG);
            obs("paused-for-cache", MPVLib.MPV_FORMAT_FLAG);
            obs("eof-reached", MPVLib.MPV_FORMAT_FLAG);
            obs("dwidth", MPVLib.MPV_FORMAT_INT64);
            obs("dheight", MPVLib.MPV_FORMAT_INT64);
            obs("cache-speed", MPVLib.MPV_FORMAT_DOUBLE);
            MPVLib.addObserver(this);
            startTick();
        } catch (Throwable t) {
            t.printStackTrace();
            mInited = false;
            postError();
        }
    }

    @Override
    public void setDataSource(String path, Map<String, String> headers) {
        try {
            if (!mInited) return;
            StringBuilder sb = new StringBuilder();
            if (headers != null) {
                for (Map.Entry<String, String> e : headers.entrySet()) {
                    if (e.getKey() == null || e.getValue() == null) continue;
                    if (sb.length() > 0) sb.append(",");
                    sb.append(e.getKey()).append(": ").append(e.getValue());
                }
            }
            if (sb.length() > 0) MPVLib.setPropertyString("http-header-fields", sb.toString());
            mPrepared = false;
            mCompleted = false;
            mPositionMs = 0L;
            mDurationMs = 0L;
            MPVLib.command(new String[]{"loadfile", path, "replace"});
            mMain.removeCallbacks(mStartTimeout);
            mMain.postDelayed(mStartTimeout, START_TIMEOUT_MS);
        } catch (Throwable t) {
            t.printStackTrace();
            postError();
        }
    }

    @Override
    public void setDataSource(AssetFileDescriptor fd) {
        try {
            if (fd == null) return;
            setDataSource("fd://" + fd.getFileDescriptor().toString(), null);
        } catch (Throwable t) {
            postError();
        }
    }

    @Override
    public void prepareAsync() {
        // mpv 的 loadfile 本身就是异步加载，这里无需额外动作
    }

    @Override
    public void start() {
        try {
            if (mInited) MPVLib.setPropertyBoolean("pause", Boolean.FALSE);
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void pause() {
        try {
            if (mInited) MPVLib.setPropertyBoolean("pause", Boolean.TRUE);
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void stop() {
        try {
            if (mInited) MPVLib.command(new String[]{"stop"});
        } catch (Throwable ignored) {
        }
        mPrepared = false;
        mSpeedBps = 0L;
        mMain.removeCallbacks(mStartTimeout);
        stopTick();
    }

    @Override
    public void reset() {
        stop();
    }

    @Override
    public boolean isPlaying() {
        return mPrepared && !mPaused && !mCompleted;
    }

    @Override
    public void seekTo(long time) {
        try {
            if (mInited) {
                MPVLib.command(new String[]{"seek", String.format(Locale.US, "%.3f", time / 1000f), "absolute+exact"});
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void release() {
        mReleased = true;
        mMain.removeCallbacks(mStartTimeout);
        stopTick();
        try {
            if (mInited) {
                MPVLib.removeObserver(this);
                try {
                    MPVLib.detachSurface();
                } catch (Throwable ignored) {
                }
                MPVLib.destroy();
            }
        } catch (Throwable ignored) {
        }
        mInited = false;
    }

    @Override
    public long getCurrentPosition() {
        return mPositionMs;
    }

    @Override
    public long getDuration() {
        return mDurationMs;
    }

    @Override
    public int getBufferedPercentage() {
        try {
            if (mDurationMs <= 0) return 0;
            long p = mCacheMs * 100 / mDurationMs;
            if (p < 0) p = 0;
            if (p > 100) p = 100;
            return (int) p;
        } catch (Throwable t) {
            return 0;
        }
    }

    @Override
    public void setSurface(Surface surface) {
        try {
            if (!mInited) return;
            if (surface != null && surface.isValid()) MPVLib.attachSurface(surface);
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void setDisplay(SurfaceHolder holder) {
        setSurface(holder == null ? null : holder.getSurface());
    }

    @Override
    public void setVolume(float v1, float v2) {
        try {
            if (mInited) MPVLib.setPropertyDouble("volume", Double.valueOf(Math.max(v1, v2) * 100.0));
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void setLooping(boolean isLooping) {
        mLooping = isLooping;
        try {
            if (mInited) MPVLib.setPropertyString("loop-file", isLooping ? "inf" : "no");
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void setOptions() {
    }

    @Override
    public void setSpeed(float speed) {
        mSpeed = speed;
        try {
            if (mInited) MPVLib.setPropertyDouble("speed", Double.valueOf(speed));
        } catch (Throwable ignored) {
        }
    }

    @Override
    public float getSpeed() {
        return mSpeed;
    }

    @Override
    public long getTcpSpeed() {
        return mSpeedBps;
    }

    /**
     * 统一轮询（500ms 一次）。
     * mpv 的 observe 在某些机型/某些属性上会丢事件（dwidth、cache-speed 尤其明显），
     * 只靠回调会出现「画面比例全都不生效、右上角永远 0bps」。这里改成主动轮询兜底，
     * 事件只做快速通道，两条腿走路。
     */
    private final Runnable mTick = new Runnable() {
        @Override
        public void run() {
            if (mReleased) return;
            if (mInited && mPrepared) {
                try {
                    Double tp = MPVLib.getPropertyDouble("time-pos");
                    if (tp != null && tp >= 0) mPositionMs = (long) (tp * 1000);
                    Double du = MPVLib.getPropertyDouble("duration");
                    if (du != null && du > 0) mDurationMs = (long) (du * 1000);
                    Double ct = MPVLib.getPropertyDouble("demuxer-cache-time");
                    if (ct != null && ct >= 0) mCacheMs = (long) (ct * 1000);
                    long bps = 0L;
                    Double cs = MPVLib.getPropertyDouble("cache-speed");
                    if (cs != null) bps = (long) (double) cs;
                    if (bps <= 0) {
                        // cache-speed 在本版 libmpv 上取不到时，退回按进程流量估算（与 EXO 口径一致）
                        try {
                            bps = PlayerUtils.getNetSpeed(mAppContext);
                        } catch (Throwable ignored) {
                        }
                    }
                    if (bps > 0) mSpeedBps = bps;
                    String st = getStrProp("sub-text");
                    if (st == null) st = "";
                    if (!st.equals(mSubText)) {
                        mSubText = st;
                        final String fst = st;
                        mMain.post(new Runnable() {
                            @Override
                            public void run() {
                                if (mSubTextListener != null) mSubTextListener.onSubtitleText(fst);
                            }
                        });
                    }
                } catch (Throwable ignored) {
                }
                pollVideoSize();
            }
            mMain.postDelayed(this, 500);
        }
    };

    private void startTick() {
        mMain.removeCallbacks(mTick);
        mMain.postDelayed(mTick, 300);
    }

    private void stopTick() {
        mMain.removeCallbacks(mTick);
    }

    private int getIntProp(String key) {
        try {
            Integer v = MPVLib.getPropertyInt(key);
            return v == null ? 0 : v;
        } catch (Throwable t) {
            return 0;
        }
    }

    /** 主动取视频宽高：先 dwidth/dheight（已按旋转/像素比修正），退回 width/height。 */
    private void pollVideoSize() {
        int w = getIntProp("dwidth");
        int h = getIntProp("dheight");
        if (w <= 0 || h <= 0) {
            w = getIntProp("width");
            h = getIntProp("height");
        }
        if (w > 0 && h > 0 && (w != mVideoW || h != mVideoH)) {
            mVideoW = w;
            mVideoH = h;
            postVideoSize();
        }
    }

    private void readVideoSize() {
        pollVideoSize();
    }

    // ---------------- mpv 事件 ----------------

    @Override
    public void event(int eventId) {
        try {
            if (mReleased || !mInited) return;
            if (eventId == MPVLib.MPV_EVENT_VIDEO_RECONFIG) {
                readVideoSize();
            }
            if (eventId == MPVLib.MPV_EVENT_FILE_LOADED) {
                mMain.removeCallbacks(mStartTimeout);
                mPrepared = true;
                if (mEmbeddedSub) {
                    try {
                        MPVLib.setPropertyString("sid", "auto");
                        MPVLib.setPropertyBoolean("sub-visibility", Boolean.FALSE);
                    } catch (Throwable ignored) {
                    }
                }
                mSpeedBps = 0L;
                applyScale();
                startTick();   // stop() 会停掉轮询，这里必须重启
                readVideoSize();
                // VO 配置完成通常比 FILE_LOADED 晚一点，补两次取尺寸，避免比例一直按父容器铺满
                mMain.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        if (mPrepared && !mReleased) readVideoSize();
                    }
                }, 600);
                mMain.postDelayed(new Runnable() {
                    @Override
                    public void run() {
                        if (mPrepared && !mReleased) readVideoSize();
                    }
                }, 1500);
                final long startPos = getStartPosition();
                if (startPos > 0) {
                    seekTo(startPos);
                    markStartPositionApplied();
                }
                mMain.post(new Runnable() {
                    @Override
                    public void run() {
                        if (mPlayerEventListener != null) mPlayerEventListener.onPrepared();
                    }
                });
                start();
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void eventProperty(String name) {
    }

    @Override
    public void eventProperty(String name, long value) {
        try {
            if ("dwidth".equals(name)) {
                mVideoW = (int) value;
                postVideoSize();
            } else if ("dheight".equals(name)) {
                mVideoH = (int) value;
                postVideoSize();
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void eventProperty(String name, double value) {
        try {
            if ("time-pos".equals(name)) {
                mPositionMs = (long) (value * 1000);
            } else if ("duration".equals(name)) {
                mDurationMs = (long) (value * 1000);
            } else if ("demuxer-cache-time".equals(name)) {
                mCacheMs = (long) (value * 1000);
            } else if ("cache-speed".equals(name)) {
                mSpeedBps = (long) value;
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void eventProperty(String name, boolean value) {
        try {
            if ("pause".equals(name)) {
                mPaused = value;
            } else if ("paused-for-cache".equals(name)) {
                if (value && !mBuffering) {
                    mBuffering = true;
                    postInfo(MEDIA_INFO_BUFFERING_START);
                } else if (!value && mBuffering) {
                    mBuffering = false;
                    postInfo(MEDIA_INFO_BUFFERING_END);
                }
            } else if ("eof-reached".equals(name)) {
                if (value && !mLooping && !mCompleted) {
                    mCompleted = true;
                    mMain.post(new Runnable() {
                        @Override
                        public void run() {
                            if (mPlayerEventListener != null) mPlayerEventListener.onCompletion();
                        }
                    });
                }
            }
        } catch (Throwable ignored) {
        }
    }

    @Override
    public void eventProperty(String name, String value) {
    }

    // ---------------- 画面比例（MPV 自己排版） ----------------

    @Override
    public void onAspectSource(int videoWidth, int videoHeight) {
        mSrcW = videoWidth;
        mSrcH = videoHeight;
        applyScale();
    }

    @Override
    public void onScreenScale(int screenScaleType) {
        mScaleType = screenScaleType;
        applyScale();
    }

    /** 把 VideoView 的比例档位翻成 mpv 的排版参数。 */
    private void applyScale() {
        if (!mInited) return;
        try {
            boolean keepAspect = true;
            String aspect = "no";
            double panscan = 0;
            switch (mScaleType) {
                case 1: aspect = "16:9"; break;
                case 2: aspect = "4:3"; break;
                case 3: keepAspect = false; break;   // 填充：拉伸铺满
                case 5: panscan = 1; break;          // 裁剪：铺满并居中裁边
                case 4: break;                       // 原始：按 1:1 像素
                default: break;                      // 默认：等比 + 黑边
            }
            MPVLib.setPropertyString("video-aspect-override", aspect);
            MPVLib.setPropertyBoolean("keepaspect", keepAspect);
            MPVLib.setPropertyDouble("panscan", panscan);
            MPVLib.setPropertyString("video-unscaled", mScaleType == 4 ? "yes" : "no");
            MPVLib.setPropertyDouble("video-align-x", Double.valueOf(0));
            MPVLib.setPropertyDouble("video-align-y", Double.valueOf(0));
        } catch (Throwable ignored) {
        }
    }

    // ---------------- 音轨 / 字幕轨 ----------------

    /** 解析 mpv 的 track-list，供播放页「音轨」菜单使用。 */
    public TrackInfo getTrackInfo() {
        TrackInfo info = new TrackInfo();
        try {
            int count = getIntProp("track-list/count");
            int aid = getIntProp("aid");
            int sid = getIntProp("sid");
            for (int i = 0; i < count; i++) {
                String type = getStrProp("track-list/" + i + "/type");
                if (type == null || type.length() == 0) continue;
                int id = getIntProp("track-list/" + i + "/id");
                String title = getStrProp("track-list/" + i + "/title");
                String lang = getStrProp("track-list/" + i + "/lang");
                String name;
                if (title != null && title.length() > 0) {
                    name = title;
                } else if (lang != null && lang.length() > 0) {
                    name = lang;
                } else {
                    name = "轨道 " + id;
                }
                TrackInfoBean b = new TrackInfoBean();
                b.trackId = id;
                b.index = i;
                b.groupIndex = i;
                b.renderId = 0;
                b.trackGroupId = 0;
                b.language = lang == null ? "" : lang;
                b.name = name;
                if ("audio".equals(type)) {
                    b.selected = (aid == id);
                    info.addAudio(b);
                } else if ("sub".equals(type)) {
                    b.selected = (sid == id);
                    info.addSubtitle(b);
                } else if ("video".equals(type)) {
                    b.selected = true;
                    info.addVideo(b);
                }
            }
        } catch (Throwable ignored) {
        }
        return info;
    }

    /** 切音轨（播放页弹窗回调）。 */
    public void setTrack(TrackInfoBean bean) {
        if (bean == null) return;
        try {
            if (mInited) MPVLib.setPropertyInt("aid", Integer.valueOf(bean.trackId));
        } catch (Throwable ignored) {
        }
    }

    private String getStrProp(String key) {
        try {
            return MPVLib.getPropertyString(key);
        } catch (Throwable t) {
            return null;
        }
    }

    // ---------------- 内嵌字幕（文字走 APP 字幕层） ----------------

    public void setSubtitleTextListener(SubtitleTextListener listener) {
        mSubTextListener = listener;
    }

    /** 有没有内嵌字幕轨（给播放页「内嵌字幕」菜单判断）。 */
    public boolean hasInternalSubtitle() {
        try {
            int count = getIntProp("track-list/count");
            for (int i = 0; i < count; i++) {
                if ("sub".equals(getStrProp("track-list/" + i + "/type"))) return true;
            }
        } catch (Throwable ignored) {
        }
        return false;
    }

    /** 选内嵌字幕轨（id 来自 track-list）。 */
    public void setSubtitleTrack(int id) {
        try {
            if (!mInited) return;
            MPVLib.setPropertyInt("sid", Integer.valueOf(id));
            mEmbeddedSub = true;
            MPVLib.setPropertyBoolean("sub-visibility", Boolean.FALSE);   // 不让 mpv 画，只解码取文字
        } catch (Throwable ignored) {
        }
    }

    /** 关掉内嵌字幕（选了外挂字幕时调用），并把 APP 字幕层清空。 */
    public void setEmbeddedSubtitle(boolean on) {
        mEmbeddedSub = on;
        try {
            if (mInited) {
                MPVLib.setPropertyString("sid", on ? "auto" : "no");
                MPVLib.setPropertyBoolean("sub-visibility", Boolean.FALSE);
            }
        } catch (Throwable ignored) {
        }
        if (!on) {
            mSubText = "";
            mMain.post(new Runnable() {
                @Override
                public void run() {
                    if (mSubTextListener != null) mSubTextListener.onSubtitleText("");
                }
            });
        }
    }

    private void postVideoSize() {
        final int w = mVideoW;
        final int h = mVideoH;
        if (w <= 0 || h <= 0) return;
        mMain.post(new Runnable() {
            @Override
            public void run() {
                if (mPlayerEventListener != null) mPlayerEventListener.onVideoSizeChanged(w, h);
            }
        });
    }

    private void postInfo(final int what) {
        mMain.post(new Runnable() {
            @Override
            public void run() {
                if (mPlayerEventListener != null) mPlayerEventListener.onInfo(what, 0);
            }
        });
    }

    private void postError() {
        mMain.post(new Runnable() {
            @Override
            public void run() {
                if (mPlayerEventListener != null) mPlayerEventListener.onError();
            }
        });
    }
}'''

TK_MPV_KERNEL_FACTORY = r'''package com.github.tvbox.osc.player;

import android.content.Context;

import xyz.doikki.videoplayer.player.PlayerFactory;

/** MPV 内核工厂：注册给 dkplayer 的 VideoView 使用。 */
public class MpvKernelPlayerFactory extends PlayerFactory<MpvKernelPlayer> {

    private final boolean mLive;

    private MpvKernelPlayerFactory(boolean live) {
        mLive = live;
    }

    public static MpvKernelPlayerFactory create() {
        return new MpvKernelPlayerFactory(false);
    }

    public static MpvKernelPlayerFactory create(boolean live) {
        return new MpvKernelPlayerFactory(live);
    }

    @Override
    public MpvKernelPlayer createPlayer(Context context) {
        return new MpvKernelPlayer(context, mLive);
    }
}'''


def apply_mpv_kernel():
    """U127 MPV 内核（第三个点播内核，最小可用版）：
    1) app 依赖 libmpv 0.5.1（内含 FFmpeg 7.1：dav1d 解 AV1、vvc 解码器、libplacebo gpu-next 做 HDR/DoVi 映射）；
    2) 新增 MpvKernelPlayer（实现 dkplayer 的 AbstractPlayer），播放/暂停/seek/缓冲/时长/倍速/音量/起播位置全接；
    3) PlayerHelper 增加第 3 项「MPV内核」，只在 API>=26 且包内确有 libmpv.so 时出现，其余情况自动回退 EXO；
    4) 播放失败自动换内核：MPV 失败 -> EXO（原逻辑只认 1<->2）；
    5) IJK 的 libplayer.so 与 mpv 的同名，改名 libijkplayer.so 并同步改加载名，否则打包直接冲突。
    只加不删：EXO/IJK 两条原路径行为不变。"""
    L = chr(10)
    # 1) 依赖
    g = jp('app/build.gradle')
    t = read_text(g)
    if 'dev.jdtech.mpv:libmpv' not in t:
        a = "    implementation 'org.nanohttpd:nanohttpd:2.3.1'"
        if t.count(a) != 1:
            fail('MPV 锚点丢失：app/build.gradle 依赖块', 'apply_mpv_kernel')
        t = t.replace(a, a + L + "    implementation 'dev.jdtech.mpv:libmpv:0.5.1'", 1)
        write_text(g, t)
        log('MPV 内核：已加 libmpv 0.5.1 依赖（FFmpeg 7.1 / dav1d / gpu-next）')
    else:
        log('MPV 内核：依赖已存在，跳过')

    # 2) 清单：库要求 minSdk 26，用 overrideLibrary 放行，运行时再按 API 判断
    m = jp('app/src/main/AndroidManifest.xml')
    t = read_text(m)
    if 'tools:overrideLibrary="dev.jdtech.mpv"' not in t:
        if 'xmlns:tools=' not in t:
            a = 'xmlns:android="http://schemas.android.com/apk/res/android"'
            if t.count(a) != 1:
                fail('MPV 锚点丢失：manifest xmlns', 'apply_mpv_kernel')
            t = t.replace(a, a + L + '    xmlns:tools="http://schemas.android.com/tools"', 1)
        i = t.find('    <uses-feature')
        if i < 0:
            fail('MPV 锚点丢失：manifest uses-feature', 'apply_mpv_kernel')
        t = t[:i] + '    <uses-sdk tools:overrideLibrary="dev.jdtech.mpv" />' + L + L + t[i:]
        write_text(m, t)
        log('MPV 内核：manifest 放行 dev.jdtech.mpv（minSdk 26，运行时判断）')

    # 3) 播放器适配层
    write_text(jp('player/src/main/java/xyz/doikki/videoplayer/player/AspectControlPlayer.java'), TK_ASPECT_CONTROL_PLAYER)
    write_text(jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java'), TK_MPV_KERNEL_PLAYER)
    write_text(jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayerFactory.java'), TK_MPV_KERNEL_FACTORY)

    # 4) PlayerHelper：名单 / 存在检测 / 分发
    fp = jp(PLAYER_HELPER)
    t = read_text(fp)
    if 'MpvKernelPlayerFactory' not in t:
        a = 'import com.github.tvbox.osc.player.IjkMediaPlayer;'
        if t.count(a) != 1:
            fail('MPV 锚点丢失：PlayerHelper import', 'apply_mpv_kernel')
        t = t.replace(a, a + L
                      + 'import com.github.tvbox.osc.player.MpvKernelPlayer;' + L
                      + 'import com.github.tvbox.osc.player.MpvKernelPlayerFactory;', 1)

        a1 = ('        } else if (playerType == 2) {' + L
              + '            playerFactory = ExoMediaPlayerFactory.create();' + L
              + '        } else {')
        b1 = ('        } else if (playerType == 2) {' + L
              + '            playerFactory = ExoMediaPlayerFactory.create();' + L
              + '        } else if (playerType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
              + '            playerFactory = MpvKernelPlayerFactory.create();' + L
              + '        } else {')
        if t.count(a1) != 1:
            fail('MPV 锚点丢失：updateCfg(playerType) 分支', 'apply_mpv_kernel')
        t = t.replace(a1, b1, 1)

        a2 = ('        } else if (playType == 2) {' + L
              + '            playerFactory = ExoMediaPlayerFactory.create();' + L
              + '        } else {')
        b2 = ('        } else if (playType == 2) {' + L
              + '            playerFactory = ExoMediaPlayerFactory.create();' + L
              + '        } else if (playType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
              + '            playerFactory = MpvKernelPlayerFactory.create();' + L
              + '        } else {')
        if t.count(a2) != 1:
            fail('MPV 锚点丢失：updateCfg(playType) 分支', 'apply_mpv_kernel')
        t = t.replace(a2, b2, 1)

        i = t.find('            playersInfo.put(2, ')
        if i < 0:
            fail('MPV 锚点丢失：playersInfo 2', 'apply_mpv_kernel')
        j = t.index(L, i)
        t = t[:j] + L + '            playersInfo.put(3, "MPV内核");' + t[j:]

        i = t.find('            playersExist.put(2, ')
        if i < 0:
            fail('MPV 锚点丢失：playersExist 2', 'apply_mpv_kernel')
        j = t.index(L, i)
        t = t[:j] + L + '            playersExist.put(3, MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance()));' + t[j:]
        write_text(fp, t)
        log('MPV 内核：PlayerHelper 已加第 3 项（API<26 自动回退 EXO）')

    # 5) 播放失败换内核：3 -> 2
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if 'playerType == 3 ? 2' not in t:
        a = 'int p_type = (playerType == 1) ? playerType + 1 : (playerType == 2) ? playerType - 1 : playerType;'
        if t.count(a) != 1:
            fail('MPV 锚点丢失：switchPlayer 类型映射', 'apply_mpv_kernel')
        t = t.replace(a, 'int p_type = (playerType == 1) ? playerType + 1 : (playerType == 2) ? playerType - 1 : (playerType == 3 ? 2 : playerType);', 1)
        write_text(vc, t)
        log('MPV 内核：MPV 播放失败自动回退 EXO')

    # 6) libplayer.so 同名冲突：IJK 侧改名 + 就地改 SONAME
    #    Android 链接器按 ELF 的 SONAME 记账：两个 so 都叫 libplayer.so 时，后加载的那个会
    #    直接复用已加载的，导致 JNI 符号对不上。所以文件名和 SONAME 必须一起换。
    #    SONAME 只能等长改写（不改文件结构）：libplayer.so -> libijk_pl.so，都是 12 字节。
    renamed = 0
    for abi in ('arm64-v8a', 'armeabi-v7a', 'x86', 'x86_64'):
        src = jp('player/src/main/jniLibs/' + abi + '/libplayer.so')
        dst = jp('player/src/main/jniLibs/' + abi + '/libijk_pl.so')
        if os.path.exists(src):
            data = open(src, 'rb').read()
            if b'libplayer.so\x00' in data:
                data = data.replace(b'libplayer.so\x00', b'libijk_pl.so\x00')
                if b'libplayer.so\x00' in data:
                    fail('MPV 内核：SONAME 改写不干净（' + abi + '）', 'apply_mpv_kernel')
            with open(src, 'wb') as f:
                f.write(data)
            if os.path.exists(dst):
                os.remove(dst)
            shutil.move(src, dst)
            renamed += 1
    ip = jp('player/src/main/java/tv/danmaku/ijk/media/player/IjkMediaPlayer.java')
    t = read_text(ip)
    a = '                    libLoader.loadLibrary("player");'
    if a in t:
        if t.count(a) != 1:
            fail('MPV 锚点丢失：IJK loadLibrary(player) 不唯一', 'apply_mpv_kernel')
        t = t.replace(a, '                    libLoader.loadLibrary("ijk_pl"); // 与 MPV 的 libplayer.so 同名，IJK 侧改名并改 SONAME', 1)
        write_text(ip, t)
    if renamed == 0 and 'loadLibrary("ijk_pl")' not in read_text(ip):
        fail('MPV 内核：libplayer.so 改名与加载名都没生效', 'apply_mpv_kernel')
    if renamed > 0:
        log('MPV 内核：IJK 的 libplayer.so -> libijk_pl.so（%d 个 ABI，SONAME 同步改写）' % renamed)
    else:
        log('MPV 内核：libplayer.so 已改过名，跳过')

    # 7) 自检
    if not os.path.exists(jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')):
        fail('MPV 内核：MpvKernelPlayer.java 未写出', 'apply_mpv_kernel')
    if 'libmpv' not in read_text(jp('app/build.gradle')):
        fail('MPV 内核：依赖未写入', 'apply_mpv_kernel')
    log('MPV 内核：接入完成（第 3 个点播内核，EXO/IJK 路径不变）')


def apply_video_center():
    """画面比例切换后播放器视图会变大/变小，FrameLayout 默认把子视图摆在左上角，
    于是「画面整体偏移、一边黑边一条」；裁剪模式还会变成只裁右下。给播放器视图加
    layout_gravity=center，小尺寸时居中留黑边、大尺寸时四边均分裁剪。"""
    targets = [
        'app/src/main/res/layout/activity_play.xml',
        'app/src/main/res/layout/activity_live_play.xml',
    ]
    changed = 0
    for rel in targets:
        fp = jp(rel)
        if not os.path.exists(fp):
            fail('播放器布局不存在：' + rel, 'apply_video_center')
        t = read_text(fp)
        if 'android:id="@+id/mVideoView"\n        android:layout_gravity="center"' in t:
            continue
        pat = re.compile(r'(android:id="@\+id/mVideoView"\r?\n)(\s*)')
        m = pat.search(t)
        if not m:
            fail('播放器布局锚点丢失：' + rel, 'apply_video_center')
        if pat.search(t, m.end()):
            fail('播放器布局锚点不唯一：' + rel, 'apply_video_center')
        indent = m.group(2) or '        '
        t = t[:m.end()] + 'android:layout_gravity="center"\n' + indent + t[m.end():]
        write_text(fp, t)
        changed += 1
    if changed:
        log('播放视图已居中（裁剪不再偏左上，%d 个布局）' % changed)
    else:
        log('播放视图已居中，跳过')


def apply_mpv_scale_owner():
    """让 MPV 内核自己排版画面，VideoView 不再缩放视图。

    原来比例是靠「按视频宽高改视图尺寸」实现的，MPV 又把画面拉伸铺满 surface，
    两层缩放叠加：切裁剪时视图比父容器高，出现上黑边 + 底部被切、整体偏移。
    这里加一个 AspectControlPlayer 接口：实现它的内核，VideoView 只把宽高和比例档位
    下发过去，视图保持铺满，由内核在整屏 surface 里做 letterbox / 拉伸 / panscan 裁剪。
    对 EXO / IJK 完全无影响（它们不实现这个接口，走的还是原来的视图缩放）。"""
    L = chr(10)
    p = jp('player/src/main/java/xyz/doikki/videoplayer/player/VideoView.java')
    t = read_text(p)
    if 'AspectControlPlayer' in t:
        log('   = 比例归属（MPV 自排版）已存在，跳过')
        return

    a = ('        mVideoSize[0] = videoWidth;' + L
         + '        mVideoSize[1] = videoHeight;' + L)
    if t.count(a) != 1:
        fail('比例归属锚点丢失：onVideoSizeChanged 头部', 'apply_mpv_scale_owner')
    t = t.replace(a, a
        + '        if (mMediaPlayer instanceof AspectControlPlayer) {' + L
        + '            // 这类内核在 surface 内部自己排版，视图保持铺满，避免双重缩放' + L
        + '            ((AspectControlPlayer) mMediaPlayer).onScreenScale(mCurrentScreenScaleType);' + L
        + '            ((AspectControlPlayer) mMediaPlayer).onAspectSource(videoWidth, videoHeight);' + L
        + '            return;' + L
        + '        }' + L, 1)

    b = ('    public void setScreenScaleType(int screenScaleType) {' + L
         + '        mCurrentScreenScaleType = screenScaleType;' + L)
    if t.count(b) != 1:
        fail('比例归属锚点丢失：setScreenScaleType', 'apply_mpv_scale_owner')
    t = t.replace(b, b
        + '        if (mMediaPlayer instanceof AspectControlPlayer) {' + L
        + '            ((AspectControlPlayer) mMediaPlayer).onScreenScale(screenScaleType);' + L
        + '        }' + L, 1)
    write_text(p, t)
    log('   + 比例归属：MPV 自排版，VideoView 不再缩放视图')


def apply_mpv_track_bridge():
    """播放页「音轨」菜单接上 MPV：原来只认 IJK/EXO，MPV 下点音轨直接弹「没有音轨」。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(p)
    if 'import com.github.tvbox.osc.player.MpvKernelPlayer;' not in t:
        a = 'import com.github.tvbox.osc.player.IjkMediaPlayer;'
        if t.count(a) != 1:
            fail('音轨菜单锚点丢失：PlayFragment import', 'apply_mpv_track_bridge')
        t = t.replace(a, a + L + 'import com.github.tvbox.osc.player.MpvKernelPlayer;', 1)
        write_text(p, t)
    if '((MpvKernelPlayer)mediaPlayer).getTrackInfo()' in t:
        log('   = 音轨菜单（MPV）已接，跳过')
        return

    b = ('        if (mediaPlayer instanceof ExoPlayer) {' + L
         + '            trackInfo = ((ExoPlayer)mediaPlayer).getTrackInfo();' + L
         + '        }')
    if t.count(b) != 1:
        fail('音轨菜单锚点丢失：getTrackInfo 分支', 'apply_mpv_track_bridge')
    t = t.replace(b, b + L
        + '        if (mediaPlayer instanceof MpvKernelPlayer) {' + L
        + '            trackInfo = ((MpvKernelPlayer)mediaPlayer).getTrackInfo();' + L
        + '        }', 1)

    c = '                    if (mediaPlayer instanceof ExoPlayer)((ExoPlayer)mediaPlayer).setTrack(value,progressKey);'
    if t.count(c) != 1:
        fail('音轨菜单锚点丢失：setTrack 调用', 'apply_mpv_track_bridge')
    t = t.replace(c, c + L
        + '                    if (mediaPlayer instanceof MpvKernelPlayer)((MpvKernelPlayer)mediaPlayer).setTrack(value);', 1)

    d = '                    if(mediaPlayer instanceof IjkMediaPlayer)mediaPlayer.seekTo(progress);'
    if t.count(d) != 1:
        fail('音轨菜单锚点丢失：切轨后 seekTo', 'apply_mpv_track_bridge')
    t = t.replace(d, '                    mediaPlayer.seekTo(progress);   // 切轨后回到原进度（MPV 也走这里）', 1)

    write_text(p, t)
    log('   + 音轨菜单：MPV 的 track-list 已接进播放页弹窗')


def apply_mpv_subtitle_bridge():
    """MPV 内嵌字幕接到 APP 字幕层：mpv 只取字幕文字（sub-text），画面上不画，
    文字交给 SimpleSubtitleView —— 字号、颜色、描边全按 APP 的字幕设置走。
    ASS 特效字幕 / 蓝光图片字幕拿不到文字，这类仍只有 mpv 自己能画（此时保留 mpv 渲染）。"""
    L = chr(10)

    # ---- ① 字幕视图：开放一个「内核给文字」的入口 ----
    pv = jp('app/src/main/java/com/github/tvbox/osc/subtitle/widget/SimpleSubtitleView.java')
    tv = read_text(pv)
    if 'showKernelSubtitleText' in tv:
        log('   = 字幕层内核入口已存在，跳过')
    else:
        a = '    private String formatText(String text) {'
        if tv.count(a) != 1:
            fail('字幕层锚点丢失：formatText', 'apply_mpv_subtitle_bridge')
        tv = tv.replace(a,
            '    /** 内核（MPV）内嵌字幕：只给文字，样式仍由本视图（字号/颜色/描边）决定。 */' + L
            + '    public void showKernelSubtitleText(String text) {' + L
            + '        if (text == null || text.length() == 0) {' + L
            + '            setText(EMPTY_TEXT);' + L
            + '        } else {' + L
            + '            setText(Html.fromHtml(formatText(text)));' + L
            + '        }' + L
            + '    }' + L + L
            + a, 1)
        write_text(pv, tv)
        log('   + 字幕层：已开 showKernelSubtitleText 入口')

    # ---- ② 播放页：内嵌字幕菜单接 MPV ----
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'import com.github.tvbox.osc.player.MpvKernelPlayer;' not in t:
        a0 = 'import com.github.tvbox.osc.player.IjkMediaPlayer;'
        if t.count(a0) != 1:
            fail('播放页锚点丢失：MpvKernelPlayer import', 'apply_mpv_subtitle_bridge')
        t = t.replace(a0, a0 + L + 'import com.github.tvbox.osc.player.MpvKernelPlayer;', 1)
        write_text(pf, t)
    if 'showKernelSubtitleText' in t:
        log('   = 播放页内嵌字幕（MPV）已接，跳过')
        return

    # 2.1 「有没有内嵌字幕」
    a = '        boolean hasInternal = mController.mSubtitleView.hasInternal || hasExoInternalSubtitle(mediaPlayer);'
    if t.count(a) != 1:
        fail('播放页锚点丢失：hasInternal', 'apply_mpv_subtitle_bridge')
    t = t.replace(a,
        '        boolean hasInternal = mController.mSubtitleView.hasInternal || hasExoInternalSubtitle(mediaPlayer)' + L
        + '                || (mediaPlayer instanceof MpvKernelPlayer && ((MpvKernelPlayer) mediaPlayer).hasInternalSubtitle());', 1)

    # 2.2 取轨道
    a = ('        } else if (mediaPlayer instanceof ExoPlayer) {' + L
         + '            trackInfo = ((ExoPlayer) mediaPlayer).getTrackInfo();' + L
         + '        }' + L
         + '        if (trackInfo == null) {' + L
         + '            Toast.makeText(mContext, "没有内置字幕", Toast.LENGTH_SHORT).show();')
    if t.count(a) != 1:
        fail('播放页锚点丢失：内嵌字幕 getTrackInfo', 'apply_mpv_subtitle_bridge')
    t = t.replace(a, ('        } else if (mediaPlayer instanceof ExoPlayer) {' + L
         + '            trackInfo = ((ExoPlayer) mediaPlayer).getTrackInfo();' + L
         + '        } else if (mediaPlayer instanceof MpvKernelPlayer) {' + L
         + '            trackInfo = ((MpvKernelPlayer) mediaPlayer).getTrackInfo();' + L
         + '        }' + L
         + '        if (trackInfo == null) {' + L
         + '            Toast.makeText(mContext, "没有内置字幕", Toast.LENGTH_SHORT).show();'), 1)

    # 2.3 点击切换
    a = ('                    } else if (mediaPlayer instanceof ExoPlayer) {' + L
         + '                        mController.mSubtitleView.setVisibility(View.GONE);')
    if t.count(a) != 1:
        fail('播放页锚点丢失：内嵌字幕分支', 'apply_mpv_subtitle_bridge')
    t = t.replace(a, ('                    } else if (mediaPlayer instanceof MpvKernelPlayer) {' + L
         + '                        // MPV：画面上的字幕关掉，只取文字交给 APP 字幕层' + L
         + '                        final MpvKernelPlayer mpv = (MpvKernelPlayer) mediaPlayer;' + L
         + '                        mController.mSubtitleView.setVisibility(View.VISIBLE);' + L
         + '                        mController.mSubtitleView.isInternal = true;' + L
         + '                        mController.mSubtitleView.showKernelSubtitleText("");' + L
         + '                        mpv.setSubtitleTextListener(new MpvKernelPlayer.SubtitleTextListener() {' + L
         + '                            @Override' + L
         + '                            public void onSubtitleText(final String text) {' + L
         + '                                if (mController == null || mController.mSubtitleView == null) return;' + L
         + '                                mController.mSubtitleView.showKernelSubtitleText(text);' + L
         + '                            }' + L
         + '                        });' + L
         + '                        mpv.setSubtitleTrack(value.trackId);' + L
         + '                    } else if (mediaPlayer instanceof ExoPlayer) {' + L
         + '                        mController.mSubtitleView.setVisibility(View.GONE);'), 1)

    # 2.4 选外挂字幕时关掉 MPV 内嵌
    a = ('    void setSubtitle(String path) {' + L
         + '        if (path != null && path .length() > 0) {' + L)
    if t.count(a) != 1:
        fail('播放页锚点丢失：setSubtitle', 'apply_mpv_subtitle_bridge')
    t = t.replace(a, ('    void setSubtitle(String path) {' + L
         + '        if (path != null && path .length() > 0) {' + L
         + '            try {' + L
         + '                if (mVideoView.getMediaPlayer() instanceof MpvKernelPlayer) {' + L
         + '                    ((MpvKernelPlayer) mVideoView.getMediaPlayer()).setEmbeddedSubtitle(false);' + L
         + '                }' + L
         + '            } catch (Throwable ignored) {' + L
         + '            }' + L), 1)

    write_text(pf, t)
    log('   + 内嵌字幕：MPV 文字已接进 APP 字幕层（字号/颜色/描边跟着设置走）')


def apply_live_mpv():
    """直播也支持 MPV 内核：原来直播的「播放解码」只有 ijk硬解 / ijk软解 / exo 三项。

    1) 直播解码列表追加 mpv（仅当设备支持 libmpv 才追加，老机器不会多出点不动的项）；
    2) LivePlayerManager 加第 4 档（索引 3 = mpv），选中/记忆/失败回退走同一条路；
    3) 直播配置带 live=true，MPV 拿到后把 20s 缓冲压到最低（直播要低延迟，不要抗抖动）。"""
    L = chr(10)

    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(ac)
    if 'playerDecoderItems.add("mpv")' in t:
        log('   = live decoder list already has mpv, skip')
    else:
        a = '        ArrayList<String> playerDecoderItems = new ArrayList<>(Arrays.asList("ijk硬解", "ijk软解", "exo"));'
        if t.count(a) != 1:
            fail('live mpv anchor lost: decoder list', 'apply_live_mpv')
        t = t.replace(a, a + L
                      + '        try {' + L
                      + '            if (com.github.tvbox.osc.player.MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
                      + '                playerDecoderItems.add("mpv");' + L
                      + '            }' + L
                      + '        } catch (Throwable ignored) {' + L
                      + '        }', 1)
        write_text(ac, t)
        log('   + live: decoder list got 4th item mpv')

    lm = jp('app/src/main/java/com/github/tvbox/osc/bean/LivePlayerManager.java')
    t = read_text(lm)
    if 'case 3:' in t:
        log('   = LivePlayerManager already has mpv, skip')
    else:
        a = '            defaultPlayerConfig.put("sc", Hawk.get(HawkConfig.LIVE_PLAY_SCALE, 0));'
        if t.count(a) != 1:
            fail('live mpv anchor lost: init cfg', 'apply_live_mpv')
        t = t.replace(a, a + L + '            defaultPlayerConfig.put("live", true);' + L
                      + '            if (defaultPlayerConfig.optInt("pl", 2) == 3 && !tvboxMpvOk()) {' + L
                      + '                defaultPlayerConfig.put("pl", 2);' + L
                      + '            }', 1)

        a2 = '                case 2:\n                    playerTypeIndex = 2;\n                    break;'
        if t.count(a2) != 1:
            fail('live mpv anchor lost: getLivePlayerType', 'apply_live_mpv')
        t = t.replace(a2, a2 + '\n                case 3:\n                    playerTypeIndex = 3;\n                    break;', 1)

        a3 = '                case 2:\n                    playerConfig.put("pl", 2);\n                    playerConfig.put("ijk", "软解码");\n                    break;'
        if t.count(a3) != 1:
            fail('live mpv anchor lost: changeLivePlayerType', 'apply_live_mpv')
        t = t.replace(a3, a3 + '\n                case 3:\n                    playerConfig.put("pl", 3);\n                    playerConfig.put("ijk", "硬解码");\n                    break;', 1)

        a4 = 'int switchPlayerType = (playerType == 1) ? 2 : (playerType == 2) ? 1 : playerType;'
        if t.count(a4) != 1:
            fail('live mpv anchor lost: switchLivePlayer', 'apply_live_mpv')
        t = t.replace(a4, 'int switchPlayerType = tvboxNextPlayerType(playerType);', 1)
        helper = ('' + L
                  + '    private static boolean tvboxMpvOk() {' + L
                  + '        try {' + L
                  + '            return com.github.tvbox.osc.player.MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance());' + L
                  + '        } catch (Throwable t) {' + L
                  + '            return false;' + L
                  + '        }' + L
                  + '    }' + L + L
                  + '    private static int tvboxNextPlayerType(int playerType) {' + L
                  + '        if (tvboxMpvOk()) return (playerType == 1) ? 2 : (playerType == 2) ? 3 : 1;' + L
                  + '        return (playerType == 1) ? 2 : (playerType == 2) ? 1 : playerType;' + L
                  + '    }' + L)
        k = t.rfind('}')
        t = t[:k] + helper + t[k:]
        write_text(lm, t)
        log('   + live: LivePlayerManager supports 4th slot mpv (remember/switch/fallback)')

    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)
    if 'MpvKernelPlayerFactory.create(playerCfg' in t:
        log('   = live flag already wired, skip')
    else:
        a = ('            Hawk.put(HawkConfig.IJK_CODEC, ijkCode);   // MPV 初始化时读全局设置，这里同步一下' + L
             + '            playerFactory = MpvKernelPlayerFactory.create();')
        if t.count(a) != 1:
            fail('live mpv anchor lost: PlayerHelper live flag', 'apply_live_mpv')
        t = t.replace(a, ('            Hawk.put(HawkConfig.IJK_CODEC, ijkCode);   // MPV 初始化时读全局设置，这里同步一下' + L
             + '            playerFactory = MpvKernelPlayerFactory.create(playerCfg != null && playerCfg.optBoolean("live", false));'), 1)
        write_text(ph, t)
        log('   + live: live flag passed to mpv factory')


def apply_ui_unify():
    """播放页控件在所有内核下统一：同样的按钮、同样的入口，内核没有的能力才隐藏。

    改三处：
      ① 音轨/视轨按钮原来只对 IJK(1)/EXO(2) 显示，MPV(3) 下直接没了 → 现在也显示；
      ② 「硬解/软解」按钮原来只在 IJK 下出现，MPV 也能软硬解 → 现在也出现，
         并且切档时把选择同步进全局设置，MPV 重新初始化直接读得到；
      ③ 视轨切换菜单补 MPV 分支（原来点开只会弹「没有视轨」）。"""
    L = chr(10)

    # ① VodController 按钮显隐
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if 'mPlayerIJKBtn.setVisibility((playerType == 1 || playerType == 3)' in t or '(playerType >= 1 && playerType <= 4)' in t:
        log('   = 播放页控件（按钮显隐）已统一，跳过')
    else:
        a = '            mPlayerIJKBtn.setVisibility(playerType == 1 ? VISIBLE : GONE);'
        if t.count(a) != 1:
            fail('控件统一锚点丢失：解码按钮', 'apply_ui_unify')
        t = t.replace(a, '            mPlayerIJKBtn.setVisibility((playerType == 1 || playerType == 3) ? VISIBLE : GONE);', 1)

        a = '            mAudioTrackBtn.setVisibility((playerType == 1 || playerType == 2) ? VISIBLE : GONE);'
        if t.count(a) != 1:
            fail('控件统一锚点丢失：音轨按钮', 'apply_ui_unify')
        t = t.replace(a, '            mAudioTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? VISIBLE : GONE);', 1)

        a = '            mVideoTrackBtn.setVisibility((playerType == 1 || playerType == 2) ? VISIBLE : GONE);'
        if t.count(a) != 1:
            fail('控件统一锚点丢失：视轨按钮', 'apply_ui_unify')
        t = t.replace(a, '            mVideoTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? VISIBLE : GONE);', 1)
        write_text(vc, t)
        log('   + 播放页控件：音轨/视轨/解码按钮对 MPV 一并显示')

    # ② MPV 支持切视轨
    mp = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(mp)
    if 'setVideoTrack' not in t:
        a = '    /** 关掉内嵌字幕'
        if t.count(a) != 1:
            fail('控件统一锚点丢失：MpvKernelPlayer', 'apply_ui_unify')
        t = t.replace(a,
            '    /** 切视轨（id 来自 track-list）。 */' + L
            + '    public void setVideoTrack(int id) {' + L
            + '        try {' + L
            + '            if (mInited) MPVLib.setPropertyInt("vid", Integer.valueOf(id));' + L
            + '        } catch (Throwable ignored) {' + L
            + '        }' + L
            + '    }' + L + L
            + a, 1)
        write_text(mp, t)
        log('   + MPV 内核：已支持切视轨（vid）')

    # ③ 视轨菜单接 MPV
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'setVideoTrack' in t:
        log('   = 视轨菜单（MPV）已接，跳过')
    else:
        a = ('        } else if (mediaPlayer instanceof ExoPlayer) {' + L
             + '            trackInfo = ((ExoPlayer) mediaPlayer).getTrackInfo();' + L
             + '        }' + L
             + '        if (trackInfo == null || trackInfo.getVideo().isEmpty()) {')
        if t.count(a) != 1:
            fail('控件统一锚点丢失：视轨 getTrackInfo', 'apply_ui_unify')
        t = t.replace(a, ('        } else if (mediaPlayer instanceof ExoPlayer) {' + L
             + '            trackInfo = ((ExoPlayer) mediaPlayer).getTrackInfo();' + L
             + '        } else if (mediaPlayer instanceof MpvKernelPlayer) {' + L
             + '            trackInfo = ((MpvKernelPlayer) mediaPlayer).getTrackInfo();' + L
             + '        }' + L
             + '        if (trackInfo == null || trackInfo.getVideo().isEmpty()) {'), 1)

        a = ('                    } else if (mediaPlayer instanceof ExoPlayer) {' + L
             + '                        ((ExoPlayer) mediaPlayer).setTrack(value, "");' + L
             + '                    }')
        if t.count(a) != 1:
            fail('控件统一锚点丢失：视轨切换', 'apply_ui_unify')
        t = t.replace(a, ('                    } else if (mediaPlayer instanceof ExoPlayer) {' + L
             + '                        ((ExoPlayer) mediaPlayer).setTrack(value, "");' + L
             + '                    } else if (mediaPlayer instanceof MpvKernelPlayer) {' + L
             + '                        ((MpvKernelPlayer) mediaPlayer).setVideoTrack(value.trackId);' + L
             + '                    }'), 1)
        write_text(pf, t)
        log('   + 视轨菜单：MPV 的 track-list 已接进播放页弹窗')

    # ④ 解码档位同步给 MPV（MPV 初始化读全局设置）
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)
    if 'HawkConfig.IJK_CODEC, ijkCode' not in t:
        a = '        } else if (playerType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
        if t.count(a) < 1:
            fail('控件统一锚点丢失：PlayerHelper MPV 分支', 'apply_ui_unify')
        t = t.replace(a, '        } else if (playerType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
                      + '            Hawk.put(HawkConfig.IJK_CODEC, ijkCode);   // MPV 初始化时读全局设置，这里同步一下' + L, 1)
        write_text(ph, t)
        log('   + 解码档位：切硬解/软解时同步给 MPV')


def apply_bar_stable():
    """底栏「一会多一会少」根治：
    1) 白名单原来留了个洞——带图标的『ZX推送』会被当成自家按钮保留，现在按文字一律清；
       顺手把『详情』也纳入黑名单（这两个都是源侧运行时塞进来的，不是我们的按钮）；
    2) 底栏每次重新布局都清一遍，不再只靠 600/2000/5000ms 三次定时（源常在定时之后才塞）；
    3) 能力不足的按钮（解码/音轨/视轨）从 GONE 改成 INVISIBLE：位置保留，图标不显示，
       这样切内核、换片源时整排不会左右窜。"""
    L = chr(10)
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)

    # 1) 去掉「有图标就不删」的漏洞 + 加「详情」
    old = ('                if (s.contains("推送") || s.indexOf("x推送") >= 0 || s.indexOf("X推送") >= 0) {' + L
           + '                    android.graphics.drawable.Drawable[] ds = tv.getCompoundDrawables();' + L
           + '                    boolean hasIcon = false;' + L
           + '                    for (android.graphics.drawable.Drawable d : ds) { if (d != null) { hasIcon = true; break; } }' + L
           + '                    if (!hasIcon) { g.removeView(c); continue; }' + L
           + '                }')
    if old in t:
        new = ('                if (s.contains("推送") || s.contains("详情")' + L
               + '                        || s.indexOf("x推送") >= 0 || s.indexOf("X推送") >= 0) {' + L
               + '                    g.removeView(c);   // 外来注入按钮：按文字直接清，不看有没有图标' + L
               + '                    continue;' + L
               + '                }')
        t = t.replace(old, new, 1)
        log('   + 底栏清洗：去掉「带图标就放过」的漏洞，ZX推送/详情 一律删')
    else:
        log('   = 底栏清洗逻辑已是严格模式，跳过')

    # 2) 每次布局变化都清一遍
    if 'tkPurgeOnLayout' not in t:
        anchor = '    // 延迟再清三次：源常在进页面几百毫秒后才把按钮塞进来'
        if anchor not in t:
            fail('底栏锚点丢失：tkPurgeLater', 'apply_bar_stable')
        hook = ('    // tk：底栏每次重新布局都清一遍（源会在任意时刻往里塞按钮）' + L
                + '    private void tkPurgeOnLayout() {' + L
                + '        try {' + L
                + '            final android.view.ViewGroup pg = findViewById(R.id.play_btn_group);' + L
                + '            if (pg == null || pg.getTag(R.id.play_btn_group) != null) return;' + L
                + '            pg.setTag(R.id.play_btn_group, "tk");' + L
                + '            pg.addOnLayoutChangeListener(new android.view.View.OnLayoutChangeListener() {' + L
                + '                @Override' + L
                + '                public void onLayoutChange(android.view.View v, int l, int tp, int r, int b, int ol, int ot, int or, int ob) {' + L
                + '                    tkPurgeButtons();' + L
                + '                    tkPurgeTextAll();' + L
                + '                }' + L
                + '            });' + L
                + '        } catch (Throwable ignored) {' + L
                + '        }' + L
                + '    }' + L)
        t = t.replace(anchor, hook + anchor, 1)
        # 在 tkPurgeLater 末尾调用
        a = ("            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {" + L
             + "                public void run() { tkPurgeButtons(); tkPurgeTextAll(); }" + L
             + "            }, 5000);")
        if t.count(a) != 1:
            fail('底栏锚点丢失：tkPurgeLater 5s', 'apply_bar_stable')
        t = t.replace(a, a + L + "            tkPurgeOnLayout();", 1)
        log('   + 底栏清洗：每次布局变化再清一次（不再只靠定时）')

    # 3) 三个按钮 GONE -> INVISIBLE
    pairs = [
        ('mPlayerIJKBtn.setVisibility((playerType == 1 || playerType == 3) ? VISIBLE : GONE);',
         'mPlayerIJKBtn.setVisibility((playerType == 1 || playerType == 3) ? VISIBLE : INVISIBLE);'),
        ('mAudioTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? VISIBLE : GONE);',
         'mAudioTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? VISIBLE : INVISIBLE);'),
        ('mVideoTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? VISIBLE : GONE);',
         'mVideoTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? VISIBLE : INVISIBLE);'),
    ]
    hit = 0
    for a, b in pairs:
        if a in t:
            t = t.replace(a, b, 1)
            hit += 1
    if hit:
        log('   + 底栏占位：解码/音轨/视轨 能力不足时留位不显示，整排位置恒定')
    write_text(vc, t)


def apply_ijk_guard():
    """IJK 兜底：库真加载不了就自动走 EXO，不给你黑屏 0x0。
    再加一条：外播（MX/VLC/其他）调完不管成败都把配置落回 EXO，
    否则下次进播放页还停在『其他』，一直黑屏转圈。"""
    L = chr(10)
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)

    if 'tvboxIjkOk' not in t:
        a = '    public static void updateCfg(VideoView videoView) {'
        if t.count(a) != 1:
            fail('IJK 兜底锚点丢失', 'apply_ijk_guard')
        helper = ('    // tk：IJK 的 so 现在叫 libijk_pl.so（跟 MPV 的 libplayer.so 错开），这里真加载一次做判定' + L
                  + '    private static int tkIjkOk = -1;' + L
                  + '    public static boolean tvboxIjkOk() {' + L
                  + '        if (tkIjkOk >= 0) return tkIjkOk == 1;' + L
                  + '        boolean ok = false;' + L
                  + '        try {' + L
                  + '            System.loadLibrary("ijk_pl");' + L
                  + '            ok = true;' + L
                  + '        } catch (Throwable t1) {' + L
                  + '            try {' + L
                  + '                System.loadLibrary("player");' + L
                  + '                ok = true;' + L
                  + '            } catch (Throwable t2) {' + L
                  + '                ok = false;' + L
                  + '            }' + L
                  + '        }' + L
                  + '        tkIjkOk = ok ? 1 : 0;' + L
                  + '        return ok;' + L
                  + '    }' + L + L)
        t = t.replace(a, helper + a, 1)

        b = '        IJKCode codec = ApiConfig.get().getIJKCodec(ijkCode);' + L + '        PlayerFactory playerFactory;'
        if t.count(b) != 1:
            fail('IJK 兜底锚点丢失：updateCfg 主体', 'apply_ijk_guard')
        t = t.replace(b, '        IJKCode codec = ApiConfig.get().getIJKCodec(ijkCode);' + L
                      + '        if (playerType == 1 && !tvboxIjkOk()) playerType = 2;   // IJK 库加载失败，直接走 EXO' + L
                      + '        PlayerFactory playerFactory;', 1)
        write_text(ph, t)
        log('   + IJK 兜底：库加载失败自动回落 EXO（不再黑屏）')

    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkExtFallback' not in t:
        a = ('                                setTip("调用外部播放器" + PlayerHelper.getPlayerName(playerType) + (callResult ? "成功" : "失败"), callResult, !callResult);' + L
             + '                                return;')
        if t.count(a) != 1:
            fail('外播回落锚点丢失', 'apply_ijk_guard')
        t = t.replace(a, ('                                setTip("调用外部播放器" + PlayerHelper.getPlayerName(playerType) + (callResult ? "成功" : "失败"), callResult, !callResult);' + L
             + '                                try {' + L
             + '                                    mVodPlayerCfg.put("pl", 2);   // tkExtFallback：外播调完落回 EXO，避免下次进来还停在「其他」黑屏' + L
             + '                                } catch (Throwable ignored) {' + L
             + '                                }' + L
             + '                                return;'), 1)
        write_text(pf, t)
        log('   + 外播回落：调用完自动把内核落回 EXO')


def apply_portrait_fix():
    """竖屏画面：宽度撑满、按视频比例算高、垂直居中；顺带把竖屏 9 格钉死。

    实机证据（1440×3200 竖屏截图）：画面被拉到 1440×1340 再横向裁切 —— 等于按容器
    高度填满了，脸被放大到只看见一条。根因是竖屏时还套用横屏的「填满」测量。
    这里改成 contain：宽满、高按比例，超出屏幕就按高反算，永远居中。"""
    L = chr(10)

    # ① 竖屏时 updatePlayerCfgView 不许把三个按钮放出来
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if 'tkPortraitNow' in t:
        log('   = 竖屏按钮守卫已存在，跳过')
    else:
        a = '            mPlayerIJKBtn.setVisibility((playerType == 1 || playerType == 3) ? VISIBLE : INVISIBLE);'
        if t.count(a) != 1:
            fail('竖屏守卫锚点丢失：解码按钮', 'apply_portrait_fix')
        t = t.replace(a,
            '            boolean tkPortraitNow = getResources().getConfiguration().orientation == android.content.res.Configuration.ORIENTATION_PORTRAIT;' + L
            + a.replace('? VISIBLE', '? (!tkPortraitNow ? VISIBLE : INVISIBLE)'), 1)

        for fld in ('mAudioTrackBtn', 'mVideoTrackBtn'):
            a2 = ('            %s.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? VISIBLE : INVISIBLE);' % fld)
            if t.count(a2) != 1:
                fail('竖屏守卫锚点丢失：' + fld, 'apply_portrait_fix')
            t = t.replace(a2, a2.replace('? VISIBLE', '? (!tkPortraitNow ? VISIBLE : INVISIBLE)'), 1)
        write_text(vc, t)
        log('   + 竖屏 9 格：解码/音轨/视轨 竖屏下不再被刷出来')

    # ② VideoView 竖屏 contain + 居中
    vv = jp('player/src/main/java/xyz/doikki/videoplayer/player/VideoView.java')
    t = read_text(vv)
    if 'tkApplyPortraitFit' in t:
        log('   = 竖屏画面适配已存在，跳过')
        return

    a = ('        if (mRenderView != null) {' + L
         + '            mRenderView.setScaleType(mCurrentScreenScaleType);' + L
         + '            mRenderView.setVideoSize(videoWidth, videoHeight);' + L
         + '        }' + L
         + '        tkAspectRefresh();')
    if t.count(a) != 1:
        fail('竖屏画面锚点丢失：onVideoSizeChanged', 'apply_portrait_fix')
    t = t.replace(a, a + L + '        tkApplyPortraitFit(videoWidth, videoHeight);', 1)

    # 方法：插到 onVideoSizeChanged 之前
    method = ('    /** tk：竖屏按 contain 排版（宽满 / 高按比例 / 居中），避免按容器高度填满再横向裁切。 */' + L
              + '    private void tkApplyPortraitFit(int vw, int vh) {' + L
              + '        try {' + L
              + '            if (vw <= 0 || vh <= 0) return;' + L
              + '            if (mMediaPlayer instanceof AspectControlPlayer) return;   // MPV 自己在 surface 里排版' + L
              + '            boolean portrait = getResources().getConfiguration().orientation' + L
              + '                    == android.content.res.Configuration.ORIENTATION_PORTRAIT;' + L
              + '            if (!portrait) return;' + L
              + '            android.view.ViewGroup.LayoutParams lp = getLayoutParams();' + L
              + '            if (lp == null) return;' + L
              + '            int pw = 0, ph = 0;' + L
              + '            if (getParent() instanceof android.view.View) {' + L
              + '                pw = ((android.view.View) getParent()).getWidth();' + L
              + '                ph = ((android.view.View) getParent()).getHeight();' + L
              + '            }' + L
              + '            if (pw <= 0) pw = getResources().getDisplayMetrics().widthPixels;' + L
              + '            if (ph <= 0) ph = getResources().getDisplayMetrics().heightPixels;' + L
              + '            double r = (double) vw / (double) vh;' + L
              + '            int w = pw;' + L
              + '            int h = (int) Math.round(pw / r);' + L
              + '            if (h > ph) {' + L
              + '                h = ph;' + L
              + '                w = (int) Math.round(ph * r);' + L
              + '            }' + L
              + '            if (w <= 0 || h <= 0) return;' + L
              + '            lp.width = w;' + L
              + '            lp.height = h;' + L
              + '            if (lp instanceof android.widget.FrameLayout.LayoutParams) {' + L
              + '                ((android.widget.FrameLayout.LayoutParams) lp).gravity = android.view.Gravity.CENTER;' + L
              + '            }' + L
              + '            setLayoutParams(lp);' + L
              + '            requestLayout();' + L
              + '            invalidate();' + L
              + '        } catch (Throwable ignored) {' + L
              + '        }' + L
              + '    }' + L + L
              + '    @Override' + L
              + '    protected void onSizeChanged(int w, int h, int oldw, int oldh) {' + L
              + '        super.onSizeChanged(w, h, oldw, oldh);' + L
              + '        if (w != oldw || h != oldh) tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L
              + '    }' + L + L)

    anchor = L + '    @Override' + L + '    public void onVideoSizeChanged(int videoWidth, int videoHeight) {'
    if t.count(anchor) != 1:
        fail('竖屏画面锚点丢失：方法位', 'apply_portrait_fix')
    t = t.replace(anchor, L + method + '    @Override' + L + '    public void onVideoSizeChanged(int videoWidth, int videoHeight) {', 1)
    write_text(vv, t)
    log('   + 竖屏画面：contain 排版 + 居中，旋屏后重算（不再按容器高度填满）')


def apply_detail_button():
    """底栏那个「详情」留着，并补一个图标（原先是纯文字，跟旁边一排图标按钮不搭）。

    它是源侧运行时塞进来的 TextView，没有 id、没有 drawable。做法：
      1) 清洗时把「详情」从黑名单里摘出来（ZX推送照旧删）；
      2) 命中「详情」就给它挂一个自绘的文档图标（顶部、居中），
         顺便补齐 compoundDrawablePadding，让它和别的按钮一样「上图下字」。"""
    L = chr(10)

    # ① 自绘图标（矢量，不引外部资源）
    ic = jp('app/src/main/res/drawable/tk_ic_detail.xml')
    write_text(ic, ('<?xml version="1.0" encoding="utf-8"?>' + L
                    + '<vector xmlns:android="http://schemas.android.com/apk/res/android"' + L
                    + '    android:width="24dp"' + L
                    + '    android:height="24dp"' + L
                    + '    android:viewportWidth="24"' + L
                    + '    android:viewportHeight="24">' + L
                    + '    <path' + L
                    + '        android:fillColor="#FFFFFF"' + L
                    + '        android:fillType="evenOdd"' + L
                    + '        android:pathData="M6.2,3h8.6l5,5v12.2a0.8,0.8 0 0 1 -0.8,0.8H6.2a0.8,0.8 0 0 1 -0.8,-0.8V3.8a0.8,0.8 0 0 1 0.8,-0.8zM14,4.6V9h4.4L14,4.6zM8.4,11.6h7.6v1.5H8.4zM8.4,14.6h7.6v1.5H8.4zM8.4,17.6h4.8v1.5H8.4z"/>' + L
                    + '</vector>' + L))

    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)

    # ② 详情从删除名单里摘出来，改成「打图标后保留」
    old = ('                if (s.contains("推送") || s.contains("详情")' + L
           + '                        || s.indexOf("x推送") >= 0 || s.indexOf("X推送") >= 0) {' + L
           + '                    g.removeView(c);   // 外来注入按钮：按文字直接清，不看有没有图标' + L
           + '                    continue;' + L
           + '                }')
    if 'tkStyleDetail(tv)' in t:
        log('   = 底栏「详情」已保留并挂过图标，跳过')
        return
    if old not in t:
        fail('详情按钮锚点丢失：清洗条件', 'apply_detail_button')
    new = ('                if (s.contains("详情")) {' + L
           + '                    tkStyleDetail(tv);   // tk：详情保留，补图标' + L
           + '                    continue;' + L
           + '                }' + L
           + '                if (s.contains("推送") || s.indexOf("x推送") >= 0 || s.indexOf("X推送") >= 0) {' + L
           + '                    g.removeView(c);   // 外来注入按钮：按文字直接清，不看有没有图标' + L
           + '                    continue;' + L
           + '                }')
    t = t.replace(old, new, 1)

    # ③ 无 id 的分支：命中详情也不许删
    old2 = ('                if (c.findViewById(R.id.tk_slot_start) != null || c.findViewById(R.id.tk_slot_end) != null) continue;' + L
            + '                g.removeView(c);')
    if old2 not in t:
        fail('详情按钮锚点丢失：无 id 分支', 'apply_detail_button')
    new2 = ('                if (c.findViewById(R.id.tk_slot_start) != null || c.findViewById(R.id.tk_slot_end) != null) continue;' + L
            + '                if (tkDetailIn(c)) continue;   // tk：源塞的「详情」保留' + L
            + '                g.removeView(c);')
    t = t.replace(old2, new2, 1)

    # ④ 加两个工具方法
    anchor = '    // 延迟再清三次：源常在进页面几百毫秒后才把按钮塞进来'
    if anchor not in t:
        fail('详情按钮锚点丢失：方法位', 'apply_detail_button')
    helper = ('    // tk：「详情」是源塞进来的纯文字按钮，给它挂个文档图标，跟别的按钮一个样式' + L
              + '    private void tkStyleDetail(android.widget.TextView tv) {' + L
              + '        try {' + L
              + '            android.graphics.drawable.Drawable[] ds = tv.getCompoundDrawables();' + L
              + '            if (ds[1] != null) return;   // 已经有顶图标，不重复挂' + L
              + '            android.graphics.drawable.Drawable d = getResources().getDrawable(R.drawable.tk_ic_detail);' + L
              + '            if (d == null) return;' + L
              + '            int s = (int) (tv.getTextSize() * 1.35f);' + L
              + '            d.setBounds(0, 0, s, s);' + L
              + '            tv.setCompoundDrawables(null, d, null, null);' + L
              + '            tv.setCompoundDrawablePadding((int) (tv.getTextSize() * 0.35f));' + L
              + '            tv.setGravity(android.view.Gravity.CENTER_HORIZONTAL);' + L
              + '        } catch (Throwable ignored) {' + L
              + '        }' + L
              + '    }' + L + L
              + '    private boolean tkDetailIn(android.view.View v) {' + L
              + '        if (v instanceof android.widget.TextView) {' + L
              + '            CharSequence cs = ((android.widget.TextView) v).getText();' + L
              + '            if (cs != null && cs.toString().contains("详情")) {' + L
              + '                tkStyleDetail((android.widget.TextView) v);' + L
              + '                return true;' + L
              + '            }' + L
              + '        }' + L
              + '        if (v instanceof android.view.ViewGroup) {' + L
              + '            android.view.ViewGroup g = (android.view.ViewGroup) v;' + L
              + '            for (int i = 0; i < g.getChildCount(); i++) {' + L
              + '                if (tkDetailIn(g.getChildAt(i))) return true;' + L
              + '            }' + L
              + '        }' + L
              + '        return false;' + L
              + '    }' + L)
    t = t.replace(anchor, helper + anchor, 1)

    write_text(vc, t)
    log('   + 底栏「详情」保留并补图标（ZX推送照旧删）')


def apply_mpv_smooth():
    """MPV 三处手感修正（不动其它内核）：

    1) 右上角网速「切过去就不动」：原来 `if (bps > 0) mSpeedBps = bps;` ——
       只要 cache-speed 掉到 0，或者一开始取不到，就永远停在旧值上，显示像冻结。
       改成每轮都赋值（0 也写），并且 getTcpSpeed() 现场取值 + 进程流量兜底，
       谁调都是新鲜读数。
    2) 卡顿：每 500ms 都去读一次 `sub-text`（libass 要解析整条字幕），
       内嵌字幕没开的时候纯属白烧 CPU。改成只在开了内嵌字幕时才读。
    3) 起播慢：cache-pause 默认会让画面等缓冲，点播又设了 cache-secs=20，
       体感就是「点了半天不动」。关掉 cache-pause，预读降到 8s。
    """
    L = chr(10)
    mp = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(mp)

    # ① 网速每轮刷新
    a = ('                    if (bps > 0) mSpeedBps = bps;' + L)
    if a in t:
        t = t.replace(a, '                    mSpeedBps = bps;   // tk：0 也写，别停在旧值上' + L, 1)
        log('   + MPV 网速：每轮刷新（不再冻结在旧值）')
    else:
        log('   = MPV 网速已是每轮刷新，跳过')

    # ② getTcpSpeed 现场取值
    a = ('    public long getTcpSpeed() {' + L + '        return mSpeedBps;' + L + '    }')
    if a in t:
        t = t.replace(a, ('    public long getTcpSpeed() {' + L
                          + '        try {' + L
                          + '            Double cs = MPVLib.getPropertyDouble("cache-speed");' + L
                          + '            if (cs != null && cs > 0) return (long) (double) cs;' + L
                          + '        } catch (Throwable ignored) {' + L
                          + '        }' + L
                          + '        long n = 0L;' + L
                          + '        try {' + L
                          + '            n = PlayerUtils.getNetSpeed(mAppContext);' + L
                          + '        } catch (Throwable ignored) {' + L
                          + '        }' + L
                          + '        return n > 0 ? n : mSpeedBps;' + L
                          + '    }'), 1)
        log('   + MPV 网速：getTcpSpeed 现场取值 + 进程流量兜底')

    # ③ 内嵌字幕没开就不读 sub-text
    a = ('                    String st = getStrProp("sub-text");' + L
         + '                    if (st == null) st = "";' + L
         + '                    if (!st.equals(mSubText)) {')
    if a in t:
        t = t.replace(a, ('                    if (mEmbeddedSub) {   // tk：没开内嵌字幕就不去解析，省 CPU' + L
                          + '                    String st = getStrProp("sub-text");' + L
                          + '                    if (st == null) st = "";' + L
                          + '                    if (!st.equals(mSubText)) {'), 1)
        # 补右括号：原块结束在 mMain.post(...) 之后
        b = ('                        });' + L
             + '                    }' + L
             + '                } catch (Throwable ignored) {' + L
             + '                }' + L
             + '                pollVideoSize();')
        if b in t:
            t = t.replace(b, ('                        });' + L
                              + '                    }' + L
                              + '                    }' + L
                              + '                } catch (Throwable ignored) {' + L
                              + '                }' + L
                              + '                pollVideoSize();'), 1)
            log('   + MPV 卡顿：sub-text 只在开内嵌字幕时读')
        else:
            fail('MPV 卡顿锚点丢失：tick 收尾', 'apply_mpv_smooth')
    else:
        log('   = MPV sub-text 已是按需读，跳过')

    # ④ 起播提速
    a = ('                opt("cache", "yes");' + L
         + '                opt("cache-secs", "20");')
    if a in t:
        t = t.replace(a, ('                opt("cache", "yes");' + L
                          + '                opt("cache-pause", "no");        // tk：不等缓冲，点了就出画面' + L
                          + '                opt("demuxer-readahead-secs", "8");' + L
                          + '                opt("cache-secs", "20");'), 1)
        log('   + MPV 起播：关掉 cache-pause，预读 8s')
    else:
        log('   = MPV 起播参数已调过，跳过')

    write_text(mp, t)


def apply_switch_keep_pos():
    """切内核不再从头开始：切之前记下播放位置，重新起播后 seek 回去。
    原来切内核 = release + 重新 setDataSource，一定从 0 起，体感就是「切一下白等几秒」。
    只做一件事：position > 3s 才记（短线/刚点是没必要），起播回调里恢复一次就清掉。"""
    L = chr(10)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkResumePos' in t:
        log('   = 切内核保留进度已存在，跳过')
        return

    # ① 字段
    a = '    private boolean hasAutoSwitchedPlayer = false;'
    if t.count(a) != 1:
        fail('切内核锚点丢失：字段位', 'apply_switch_keep_pos')
    t = t.replace(a, a + L + '    private long tkResumePos = 0L;   // tk：切内核前的位置', 1)

    # ② 切之前记位置
    a = ('            public void replay(boolean replay) {' + L
         + '                autoRetryCount = 0;' + L
         + '                hasAutoSwitchedPlayer = false;' + L
         + '                triedLineFlags.clear();')
    if t.count(a) != 1:
        fail('切内核锚点丢失：replay', 'apply_switch_keep_pos')
    t = t.replace(a, a + L
                  + '                try {' + L
                  + '                    if (mVideoView != null && mVideoView.getCurrentPosition() > 3000) {' + L
                  + '                        tkResumePos = mVideoView.getCurrentPosition();' + L
                  + '                    }' + L
                  + '                } catch (Throwable ignored) {' + L
                  + '                }', 1)

    # ③ 起播后恢复
    a = ('            public void prepared() {' + L
         + '                initSubtitleView();' + L
         + '                if (mVideoView != null) mVideoView.prepared();' + L
         + '                startDanmuIfReady();')
    if t.count(a) != 1:
        fail('切内核锚点丢失：prepared', 'apply_switch_keep_pos')
    t = t.replace(a, a + L
                  + '                if (tkResumePos > 0 && mVideoView != null) {' + L
                  + '                    try {' + L
                  + '                        mVideoView.seekTo((int) tkResumePos);' + L
                  + '                    } catch (Throwable ignored) {' + L
                  + '                    }' + L
                  + '                    tkResumePos = 0L;' + L
                  + '                }', 1)

    write_text(pf, t)
    log('   + 切内核：保留播放位置，起播后自动 seek 回去')


def apply_mpv_stable():
    """MPV 稳定性自救（不动内核版本、不动构建链，只在适配层补回退与复用）：

    1) 起播失败不再直接判死：15s 看门到点先退软解重载一次，仍失败就整实例重建并降
       `vo=gpu`（gpu-next 在部分机型/驱动上出不来图），两次都失败才回退 EXO。
    2) 实例复用：libmpv 全局只有一份，原来 release() 立刻 destroy()，切集/切内核每次都要
       重建 gpu 渲染上下文（1~2 秒黑屏就是它）。改成释放后留 10s，期间有新播放就直接接管，
       只改运行期可改的参数（解码方式/缓存/UA），vo、ao 保持不动。
    3) 失败重试的次数有上限（每路片源最多两次），不会变成无限重载。
    """
    L = chr(10)
    mp = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(mp)
    if 'tkStableRetry' in t:
        log('   = MPV 稳定性自救已存在，跳过')
        return

    # ① 自救状态字段
    a = '    private volatile String mSubText = "";'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：字段位', 'apply_mpv_stable')
    t = t.replace(a, a + L
                  + L
                  + '    // tk：稳定性自救状态（退软解 → 重建降 vo=gpu → 放弃），正常路径不经过' + L
                  + '    private int mStableStep = 0;' + L
                  + '    private boolean mForceSoftHw = false;' + L
                  + '    private boolean mForceGpuVo = false;' + L
                  + '    private boolean mReiniting = false;' + L
                  + '    private String mLastUrl = null;' + L
                  + '    private Map<String, String> mLastHeaders = null;' + L
                  + '    private Surface mLastSurface = null;', 1)

    # ② 实例池静态量
    a = '    private void opt(String key, String value) {'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：opt', 'apply_mpv_stable')
    t = t.replace(a, ('    // tk：实例池 —— libmpv 全局只有一份，释放后留 10s 给下一次播放复用' + L
                      + '    private static boolean sLibAlive = false;' + L
                      + '    private static Runnable sIdleDestroy = null;' + L
                      + '    private static final Handler sPoolHandler = new Handler(Looper.getMainLooper());' + L
                      + '    private static final long IDLE_KEEP_MS = 10000L;' + L
                      + L
                      + a), 1)

    # ③ vo / hwdec 支持降级
    a = '            opt("vo", "gpu-next");'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：vo', 'apply_mpv_stable')
    t = t.replace(a, '            opt("vo", mForceGpuVo ? "gpu" : "gpu-next");   // tk：降级后固定 gpu', 1)

    a = '            opt("hwdec", tkSoft ? "no" : "mediacodec");'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：hwdec', 'apply_mpv_stable')
    t = t.replace(a, '            opt("hwdec", (tkSoft || mForceSoftHw) ? "no" : "mediacodec");', 1)

    # ④ 记住 Surface（重建实例后要贴回同一块）
    a = ('    public void setSurface(Surface surface) {' + L
         + '        try {' + L
         + '            if (!mInited) return;')
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：setSurface', 'apply_mpv_stable')
    t = t.replace(a, ('    public void setSurface(Surface surface) {' + L
                      + '        try {' + L
                      + '            mLastSurface = surface;   // tk：重建实例回来还得贴这块 Surface' + L
                      + '            if (!mInited) return;'), 1)

    # ⑤ 记住片源，每次新片源重置自救次数
    a = '            if (sb.length() > 0) MPVLib.setPropertyString("http-header-fields", sb.toString());'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：setDataSource', 'apply_mpv_stable')
    t = t.replace(a, a + L
                  + '            mLastUrl = path;' + L
                  + '            mLastHeaders = headers;' + L
                  + '            if (!mReiniting) mStableStep = 0;   // tk：每路新片源各自两次机会', 1)

    # ⑥ 15s 看门到点 → 先自救，不直接报错
    a = '            if (!mPrepared) postError();'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：看门', 'apply_mpv_stable')
    t = t.replace(a, '            if (!mPrepared) tkStableRetry();', 1)

    # ⑦ 释放后不立刻销毁，留 10s
    a = ('                MPVLib.removeObserver(this);' + L
         + '                try {' + L
         + '                    MPVLib.detachSurface();' + L
         + '                } catch (Throwable ignored) {' + L
         + '                }' + L
         + '                MPVLib.destroy();')
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：release', 'apply_mpv_stable')
    t = t.replace(a, ('                MPVLib.removeObserver(this);' + L
                      + '                try {' + L
                      + '                    MPVLib.detachSurface();' + L
                      + '                } catch (Throwable ignored) {' + L
                      + '                }' + L
                      + '                try {' + L
                      + '                    MPVLib.command(new String[]{"stop"});' + L
                      + '                } catch (Throwable ignored) {' + L
                      + '                }' + L
                      + '                // tk：先留着不销毁，10 秒内还有新播放（切集/切内核）直接复用' + L
                      + '                sLibAlive = true;' + L
                      + '                tkScheduleIdleDestroy();'), 1)

    # ⑧ initPlayer 开头接管池里的实例
    a = ('    @Override' + L
         + '    public void initPlayer() {' + L
         + '        if (mInited) return;' + L
         + '        if (!isSupported(mAppContext)) {')
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：initPlayer', 'apply_mpv_stable')
    t = t.replace(a, ('    @Override' + L
                      + '    public void initPlayer() {' + L
                      + '        if (mInited) return;' + L
                      + '        if (sLibAlive) {   // tk：池里还有实例，直接接管（省一次 gpu 上下文创建）' + L
                      + '            if (sIdleDestroy != null) {' + L
                      + '                sPoolHandler.removeCallbacks(sIdleDestroy);' + L
                      + '                sIdleDestroy = null;' + L
                      + '            }' + L
                      + '            try {' + L
                      + '                mReleased = false;' + L
                      + '                mInited = true;' + L
                      + '                tkApplyReuseOpts();' + L
                      + '                MPVLib.addObserver(this);' + L
                      + '                if (mLastSurface != null && mLastSurface.isValid()) MPVLib.attachSurface(mLastSurface);' + L
                      + '                applyScale();' + L
                      + '                startTick();' + L
                      + '                return;' + L
                      + '            } catch (Throwable t) {' + L
                      + '                mInited = false;' + L
                      + '            }' + L
                      + '        }' + L
                      + '        if (!isSupported(mAppContext)) {'), 1)

    # ⑨ 新建实例后标记池里活着
    a = '            MPVLib.create(mAppContext);'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：create', 'apply_mpv_stable')
    t = t.replace(a, a + L + '            sLibAlive = true;', 1)

    # ⑩ 自救方法体
    a = '    private void startTick() {'
    if t.count(a) != 1:
        fail('MPV 稳定性锚点丢失：startTick', 'apply_mpv_stable')
    methods = (
        '    /** tk：复用旧实例，只能改运行期可改的参数（vo/ao 已初始化，不能动）。 */' + L
        + '    private void tkApplyReuseOpts() {' + L
        + '        String tkCodec = "硬解码";' + L
        + '        try {' + L
        + '            tkCodec = Hawk.get(HawkConfig.IJK_CODEC, "硬解码");' + L
        + '        } catch (Throwable ignored) {' + L
        + '        }' + L
        + '        boolean tkSoft = tkCodec != null && tkCodec.contains("软");' + L
        + '        opt("hwdec", (tkSoft || mForceSoftHw) ? "no" : "mediacodec");' + L
        + '        opt("user-agent", "okhttp/3.15");' + L
        + '        try {' + L
        + '            MPVLib.setPropertyString("http-header-fields", "");   // tk：别把上一集的请求头带过来' + L
        + '        } catch (Throwable ignored) {' + L
        + '        }' + L
        + '        if (mLive) {' + L
        + '            opt("cache", "no");' + L
        + '            opt("demuxer-readahead-secs", "1");' + L
        + '            opt("network-timeout", "10");' + L
        + '        } else {' + L
        + '            opt("cache", "yes");' + L
        + '            opt("cache-pause", "no");' + L
        + '            opt("demuxer-readahead-secs", "8");' + L
        + '            opt("network-timeout", "15");' + L
        + '        }' + L
        + '    }' + L
        + L
        + '    private static void tkScheduleIdleDestroy() {' + L
        + '        if (!sLibAlive) return;' + L
        + '        if (sIdleDestroy != null) sPoolHandler.removeCallbacks(sIdleDestroy);' + L
        + '        sIdleDestroy = new Runnable() {' + L
        + '            @Override' + L
        + '            public void run() {' + L
        + '                sIdleDestroy = null;' + L
        + '                if (!sLibAlive) return;' + L
        + '                try {' + L
        + '                    MPVLib.destroy();' + L
        + '                } catch (Throwable ignored) {' + L
        + '                }' + L
        + '                sLibAlive = false;' + L
        + '            }' + L
        + '        };' + L
        + '        sPoolHandler.postDelayed(sIdleDestroy, IDLE_KEEP_MS);' + L
        + '    }' + L
        + L
        + '    /** tk：起播失败不直接判死：①退软解重载 ②重建降 vo=gpu ③才报错（共两次，不会无限重载）。 */' + L
        + '    private void tkStableRetry() {' + L
        + '        if (mReleased || mLastUrl == null || mStableStep >= 2) {' + L
        + '            postError();' + L
        + '            return;' + L
        + '        }' + L
        + '        mStableStep++;' + L
        + '        mMain.removeCallbacks(mStartTimeout);' + L
        + '        if (mStableStep == 1) {' + L
        + '            mForceSoftHw = true;' + L
        + '            try {' + L
        + '                MPVLib.setPropertyString("hwdec", "no");' + L
        + '            } catch (Throwable ignored) {' + L
        + '            }' + L
        + '            tkReloadLast();' + L
        + '        } else {' + L
        + '            tkReinitGpuVo();' + L
        + '        }' + L
        + '    }' + L
        + L
        + '    private void tkReloadLast() {' + L
        + '        try {' + L
        + '            mPrepared = false;' + L
        + '            mPositionMs = 0L;' + L
        + '            MPVLib.command(new String[]{"stop"});' + L
        + '        } catch (Throwable ignored) {' + L
        + '        }' + L
        + '        mMain.postDelayed(new Runnable() {' + L
        + '            @Override' + L
        + '            public void run() {' + L
        + '                if (mReleased || !mInited) return;' + L
        + '                try {' + L
        + '                    MPVLib.command(new String[]{"loadfile", mLastUrl, "replace"});' + L
        + '                    mMain.postDelayed(mStartTimeout, 10000);' + L
        + '                } catch (Throwable t) {' + L
        + '                    postError();' + L
        + '                }' + L
        + '            }' + L
        + '        }, 300);' + L
        + '    }' + L
        + L
        + '    /** vo 运行期改不了，只能整实例重建；只走一次，重建成 gpu 画质略降但能出图。 */' + L
        + '    private void tkReinitGpuVo() {' + L
        + '        mForceGpuVo = true;' + L
        + '        mForceSoftHw = true;' + L
        + '        final long pos = mPositionMs;' + L
        + '        try {' + L
        + '            MPVLib.removeObserver(this);' + L
        + '            try {' + L
        + '                MPVLib.detachSurface();' + L
        + '            } catch (Throwable ignored) {' + L
        + '            }' + L
        + '            MPVLib.destroy();' + L
        + '        } catch (Throwable ignored) {' + L
        + '        }' + L
        + '        sLibAlive = false;' + L
        + '        mInited = false;' + L
        + '        mPrepared = false;' + L
        + '        mMain.postDelayed(new Runnable() {' + L
        + '            @Override' + L
        + '            public void run() {' + L
        + '                if (mReleased) return;' + L
        + '                initPlayer();' + L
        + '                try {' + L
        + '                    if (mLastSurface != null && mLastSurface.isValid()) MPVLib.attachSurface(mLastSurface);' + L
        + '                } catch (Throwable ignored) {' + L
        + '                }' + L
        + '                if (mLastUrl != null) {' + L
        + '                    mReiniting = true;' + L
        + '                    setDataSource(mLastUrl, mLastHeaders);' + L
        + '                    mReiniting = false;' + L
        + '                    mMain.postDelayed(new Runnable() {' + L
        + '                        @Override' + L
        + '                        public void run() {' + L
        + '                            if (mPrepared && pos > 3000) seekTo(pos);' + L
        + '                        }' + L
        + '                    }, 1500);' + L
        + '                }' + L
        + '            }' + L
        + '        }, 400);' + L
        + '    }' + L
        + L
    )
    t = t.replace(a, methods + a, 1)

    write_text(mp, t)
    log('   + MPV 稳定：起播失败两次自救（退软解 → 重建降 vo=gpu）')
    log('   + MPV 稳定：实例 10s 复用，切集/切内核不再重建渲染上下文')


def apply_merge_kernel():
    """三个内核合一（U142）：内置只留 MPV 一套，IJK 连库带类型整体退役。

    依据：P2P/迅雷加速根本不在 IJK 里 —— 它走 com.xunlei.downloadlib（libp2p/libxl_thunder_sdk/libxl_stat），
    在 PlayFragment 里先把 magnet/ftp/tvbox-xg 解析成 http 地址再交给播放器，跟用哪个内核无关，
    所以删 IJK 不会掉 P2P，也不会掉荐片(tvbox-xg)。

    做三件事（不动 Java 类结构，只摘类型 + 摘库，编译面最小）：
      1) 删 6 个 .so：libijkffmpeg / libijksdl / libijk_pl（两个 ABI 各一套，约 26MB）；
      2) 内核列表只留 3(MPV)；1(IJK) 不再出现，老配置里的 pl=1 一律纠到 3；
         2(EXO) 保留为「隐形兜底」——列表不显示，但 MPV 起不来时 createPlayer 仍能落到它；
      3) 底部内核按钮单击只在内置内核之间循环（单内核=点击不再乱跳），外播仍可从长按菜单进。
    """
    L = chr(10)
    player_helper = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(player_helper)
    if 'tk：IJK 已并入 MPV' in t:
        log('   = 内核合一已做过，跳过')
        return

    # ① 摘库（保留 libp2p / libxl_thunder_sdk / libxl_stat —— P2P 靠它们，不是 IJK）
    gone = 0
    for abi in ('arm64-v8a', 'armeabi-v7a'):
        for so in ('libijkffmpeg.so', 'libijksdl.so', 'libijk_pl.so'):
            p = jp('player/src/main/jniLibs/%s/%s' % (abi, so))
            if os.path.isfile(p):
                os.remove(p)
                gone += 1
    log('   + 内核合一：删掉 IJK 原生库 %d 个（FFmpeg/SDL/JNI 壳，P2P 三件套保留）' % gone)

    # ② 内核列表：IJK 下线，EXO 转为隐形兜底
    a = '            playersExist.put(1, true);'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：exist 1', 'apply_merge_kernel')
    t = t.replace(a, '            playersExist.put(1, false);   // tk：IJK 已并入 MPV（库已移除）', 1)

    a = '            playersExist.put(2, true);'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：exist 2', 'apply_merge_kernel')
    t = t.replace(a, '            playersExist.put(2, false);   // tk：EXO 转隐形兜底，列表不再出现，失败时才落过去', 1)

    # ③ 类型归一：老配置里的 1 直接走 3
    a = '        if (playerType == 1 && !tvboxIjkOk()) playerType = 2;   // IJK 库加载失败，直接走 EXO'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：wrapper 归一', 'apply_merge_kernel')
    t = t.replace(a, '        if (playerType == 1) playerType = 3;   // tk：IJK 已并入 MPV', 1)

    # ④ tvboxIjkOk 整体退役
    a = ('    // tk：IJK 的 so 现在叫 libijk_pl.so（跟 MPV 的 libplayer.so 错开），这里真加载一次做判定' + L
         + '    private static int tkIjkOk = -1;' + L
         + '    public static boolean tvboxIjkOk() {' + L
         + '        if (tkIjkOk >= 0) return tkIjkOk == 1;' + L
         + '        boolean ok = false;' + L
         + '        try {' + L
         + '            System.loadLibrary("ijk_pl");' + L
         + '            ok = true;' + L
         + '        } catch (Throwable t1) {' + L
         + '            try {' + L
         + '                System.loadLibrary("player");' + L
         + '                ok = true;' + L
         + '            } catch (Throwable t2) {' + L
         + '                ok = false;' + L
         + '            }' + L
         + '        }' + L
         + '        tkIjkOk = ok ? 1 : 0;' + L
         + '        return ok;' + L
         + '    }')
    if t.count(a) != 1:
        fail('内核合一锚点丢失：tvboxIjkOk', 'apply_merge_kernel')
    t = t.replace(a, ('    // tk：IJK 已并入 MPV，库也从包里移除了，任何路径都别再尝试加载' + L
                      + '    private static int tkIjkOk = 0;' + L
                      + '    public static boolean tvboxIjkOk() {' + L
                      + '        return false;' + L
                      + '    }'), 1)

    # ⑤ 默认内核 2(EXO) → 3(MPV)
    a = '        int playerType = Hawk.get(HawkConfig.PLAY_TYPE, 2);'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：wrapper 默认值', 'apply_merge_kernel')
    t = t.replace(a, '        int playerType = Hawk.get(HawkConfig.PLAY_TYPE, 3);   // tk：默认就是唯一内置内核', 1)

    a = '        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 2);'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：updateCfg 默认值', 'apply_merge_kernel')
    t = t.replace(a, ('        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 3);' + L
                      + '        if (playType == 1) playType = 3;   // tk：老默认值纠偏'), 1)
    write_text(player_helper, t)

    # ⑥ 点播页：老配置 pl=1 / pl=0 一律归到 MPV
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    a = '(int)Hawk.get(HawkConfig.PLAY_TYPE, 2)'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：点播默认值', 'apply_merge_kernel')
    t = t.replace(a, '(int)Hawk.get(HawkConfig.PLAY_TYPE, 3)', 1)

    a = ('            if (mVodPlayerCfg.optInt("pl", 2) == 0) {' + L
         + '                mVodPlayerCfg.put("pl", 2);' + L
         + '            }')
    if t.count(a) != 1:
        fail('内核合一锚点丢失：点播纠偏', 'apply_merge_kernel')
    t = t.replace(a, ('            if (mVodPlayerCfg.optInt("pl", 3) == 0) {' + L
                      + '                mVodPlayerCfg.put("pl", 3);' + L
                      + '            }' + L
                      + '            if (mVodPlayerCfg.optInt("pl", 3) == 1) {' + L
                      + '                mVodPlayerCfg.put("pl", 3);   // tk：老配置存的 IJK 已并入 MPV' + L
                      + '            }'), 1)
    write_text(pf, t)

    # ⑦ 直播：硬/软解码两档都落到 MPV，换核不再在 IJK/EXO 间跳
    lm = jp('app/src/main/java/com/github/tvbox/osc/bean/LivePlayerManager.java')
    t = read_text(lm)
    a = '                    playerConfig.put("pl", 1);'
    if t.count(a) != 2:
        fail('内核合一锚点丢失：直播档位', 'apply_merge_kernel')
    t = t.replace(a, '                    playerConfig.put("pl", 3);   // tk：IJK 已并入 MPV（硬/软由 ijk 档位控制）')

    a = '                    playerConfig.put("pl", 2);'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：直播软解档', 'apply_merge_kernel')
    t = t.replace(a, '                    playerConfig.put("pl", 3);   // tk：EXO 退为隐形兜底', 1)

    a = 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 2))'
    if t.count(a) != 1:
        fail('内核合一锚点丢失：直播默认值', 'apply_merge_kernel')
    t = t.replace(a, 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 3))', 1)

    a = ('    private static int tvboxNextPlayerType(int playerType) {' + L
         + '        if (tvboxMpvOk()) return (playerType == 1) ? 2 : (playerType == 2) ? 3 : 1;' + L
         + '        return (playerType == 1) ? 2 : (playerType == 2) ? 1 : playerType;' + L
         + '    }')
    if t.count(a) != 1:
        fail('内核合一锚点丢失：直播换核', 'apply_merge_kernel')
    t = t.replace(a, ('    private static int tvboxNextPlayerType(int playerType) {' + L
                      + '        // tk：内置只剩 MPV，直播换核只做 MPV<->EXO 兜底，不再在 IJK 上来回跳' + L
                      + '        if (tvboxMpvOk()) return 3;' + L
                      + '        return 2;' + L
                      + '    }'), 1)
    write_text(lm, t)

    # ⑧ 底部内核按钮：单击只在内置内核里循环（单内核=点了不动，不会误跳到「其他」黑屏）
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    a = ('                    ArrayList<Integer> exsitPlayerTypes = PlayerHelper.getExistPlayerTypes();' + L
         + '                    int playerTypeIdx = 0;')
    if t.count(a) != 1:
        fail('内核合一锚点丢失：内核按钮循环', 'apply_merge_kernel')
    t = t.replace(a, ('                    ArrayList<Integer> exsitPlayerTypes = PlayerHelper.getExistPlayerTypes();' + L
                      + '                    ArrayList<Integer> tkInnerTypes = new ArrayList<>();   // tk：只循环内置内核' + L
                      + '                    for (Integer tkT : exsitPlayerTypes) {' + L
                      + '                        if (tkT != null && tkT < 10) tkInnerTypes.add(tkT);' + L
                      + '                    }' + L
                      + '                    if (!tkInnerTypes.isEmpty()) exsitPlayerTypes = tkInnerTypes;' + L
                      + '                    int playerTypeIdx = 0;'), 1)
    write_text(vc, t)

    log('   + 内核合一：列表只留 MPV，IJK 下线，EXO 转隐形兜底（P2P/荐片不走内核，未受影响）')


def apply_auto_kernel():
    """自动内核（U143）：界面上只有一个「自动」，内部先 EXO、不行换 MPV。

    为什么要这层：MPV 每次进播放页都要建 gpu 上下文 + demux 探测，起播慢 1~2 秒；
    EXO 直连系统 MediaCodec，点开就出图，但 rmvb/AV1 无硬解/ASS 这类它吃不下。
    所以默认 EXO，失败一次静默换 MPV，并把这条源记下来（pl=4 + tkAuto=mpv），
    下次同源直接 MPV，不再试错。类型 4 = 自动，列表里只出现它一个。
    """
    L = chr(10)
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)
    if 'playersInfo.put(4, "自动")' in t:
        log('   = 自动内核已存在，跳过')
        return

    # ① 名单里加「自动」
    a = '            playersInfo.put(3, "MPV内核");'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：名单', 'apply_auto_kernel')
    t = t.replace(a, a + L + '            playersInfo.put(4, "自动");', 1)

    # ② 列表只出现「自动」，2/3 都退成内部实现
    a = '            playersExist.put(3, MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance()));'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：exist 3', 'apply_auto_kernel')
    t = t.replace(a, ('            playersExist.put(3, false);   // tk：MPV 退成自动模式的兜底，不再单列' + L
                      + '            playersExist.put(4, true);    // tk：自动（EXO 优先，失败换 MPV）'), 1)

    # ③ 类型 4 在 createPlayer 前解析成真实引擎
    a = '        if (playerType == 1) playerType = 3;   // tk：IJK 已并入 MPV'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：wrapper 归一', 'apply_auto_kernel')
    t = t.replace(a, a + L
                  + '        if (playerType == 4) {   // tk：自动 = 默认 EXO，这条源上次退过 MPV 就直接 MPV' + L
                  + '            boolean tkToMpv = playerCfg != null && "mpv".equals(playerCfg.optString("tkAuto", ""));' + L
                  + '            playerType = tkToMpv ? 3 : 2;' + L
                  + '        }', 1)

    # ④ 无配置入口也走自动
    a = ('        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 3);' + L
         + '        if (playType == 1) playType = 3;   // tk：老默认值纠偏')
    if t.count(a) != 1:
        fail('自动内核锚点丢失：updateCfg', 'apply_auto_kernel')
    t = t.replace(a, ('        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 4);' + L
                      + '        if (playType == 1 || playType == 3) playType = 4;   // tk：老默认值归到自动'), 1)

    a = ('        } else if (playType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
         + '            playerFactory = MpvKernelPlayerFactory.create();' + L
         + '        } else {')
    if t.count(a) != 1:
        fail('自动内核锚点丢失：updateCfg 分支', 'apply_auto_kernel')
    t = t.replace(a, ('        } else if (playType == 4) {' + L
                      + '            playerFactory = ExoMediaPlayerFactory.create();   // tk：自动模式默认 EXO，失败由播放页换 MPV' + L
                      + '        } else if (playType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
                      + '            playerFactory = MpvKernelPlayerFactory.create();' + L
                      + '        } else {'), 1)
    write_text(ph, t)

    # ⑤ 点播页：老配置 1/3 统一归到 4；新增「失败换引擎」自救
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    a = '(int)Hawk.get(HawkConfig.PLAY_TYPE, 3)'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：点播默认值', 'apply_auto_kernel')
    t = t.replace(a, '(int)Hawk.get(HawkConfig.PLAY_TYPE, 4)', 1)

    a = ('            if (mVodPlayerCfg.optInt("pl", 3) == 1) {' + L
         + '                mVodPlayerCfg.put("pl", 3);   // tk：老配置存的 IJK 已并入 MPV' + L
         + '            }')
    if t.count(a) != 1:
        fail('自动内核锚点丢失：点播归一', 'apply_auto_kernel')
    t = t.replace(a, ('            if (mVodPlayerCfg.optInt("pl", 4) == 1) {' + L
                      + '                mVodPlayerCfg.put("pl", 4);   // tk：老配置 IJK 已并入自动' + L
                      + '            }' + L
                      + '            if (mVodPlayerCfg.optInt("pl", 4) == 3) {' + L
                      + '                mVodPlayerCfg.put("pl", 4);   // tk：老配置的 MPV 单内核 → 自动' + L
                      + '            }'), 1)

    # 自救方法
    a = '    void handleSwitchLinePlayTimeout() {'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：超时方法', 'apply_auto_kernel')
    t = t.replace(a, ('    /** tk：自动内核（pl=4）—— 默认 EXO，起播失败就换 MPV 再试一次，并把这条源记住。 */' + L
                      + '    private boolean tkAutoEngineSwitch() {' + L
                      + '        try {' + L
                      + '            if (mVodPlayerCfg == null || mVodPlayerCfg.optInt("pl", -1) != 4) return false;' + L
                      + '            if (!TextUtils.isEmpty(mVodPlayerCfg.optString("tkAuto", ""))) return false;' + L
                      + '            if (mContext == null || !MpvKernelPlayer.isSupported(mContext)) return false;' + L
                      + '            mVodPlayerCfg.put("tkAuto", "mpv");' + L
                      + '            mVodInfo.playerCfg = mVodPlayerCfg.toString();' + L
                      + '            if (mController != null) mController.setPlayerConfig(mVodPlayerCfg);' + L
                      + '            EventBus.getDefault().post(new RefreshEvent(RefreshEvent.TYPE_REFRESH, mVodPlayerCfg));' + L
                      + '            LOG.i("echo-auto kernel: EXO -> MPV");' + L
                      + '            stopParse();' + L
                      + '            if (mVideoView != null) mVideoView.release();' + L
                      + '            play(false);' + L
                      + '            return true;' + L
                      + '        } catch (Throwable th) {' + L
                      + '            th.printStackTrace();' + L
                      + '            return false;' + L
                      + '        }' + L
                      + '    }' + L
                      + L
                      + a), 1)

    # 挂到两条失败路径上（出错 / 起播超时），都排在换线路之前
    a = ('        if (err != null && err.indexOf("解析") >= 0 && webPlayUrl == null && tkNextParse()) return;' + L
         + '        if (!autoRetry()) {')
    if t.count(a) != 1:
        fail('自动内核锚点丢失：出错回调', 'apply_auto_kernel')
    t = t.replace(a, ('        if (err != null && err.indexOf("解析") >= 0 && webPlayUrl == null && tkNextParse()) return;' + L
                      + '        if (tkAutoEngineSwitch()) return;   // tk：自动模式先换引擎（EXO→MPV）' + L
                      + '        if (!autoRetry()) {'), 1)

    a = ('        if (!autoRetry()) {' + L
         + '            stopMusicSessionForFailedPlayback();' + L
         + '            setTip("播放超时", false, true);' + L
         + '        }')
    if t.count(a) != 1:
        fail('自动内核锚点丢失：超时回调', 'apply_auto_kernel')
    t = t.replace(a, ('        if (tkAutoEngineSwitch()) return;   // tk：自动模式先换引擎（EXO→MPV）' + L
                      + '        if (!autoRetry()) {' + L
                      + '            stopMusicSessionForFailedPlayback();' + L
                      + '            setTip("播放超时", false, true);' + L
                      + '        }'), 1)
    write_text(pf, t)

    # ⑥ 控制栏：类型 4 也要把「解码/音轨/视轨」按内置内核的待遇显示（不能因为改了类型就少按钮）
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    a = '            mPlayerIJKBtn.setVisibility((playerType == 1 || playerType == 3) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：解码按钮', 'apply_auto_kernel')
    t = t.replace(a, '            mPlayerIJKBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);   // tk：含自动', 1)

    a = '            mAudioTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：音轨按钮', 'apply_auto_kernel')
    t = t.replace(a, '            mAudioTrackBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);   // tk：含自动', 1)

    a = '            mVideoTrackBtn.setVisibility((playerType == 1 || playerType == 2 || playerType == 3) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：视轨按钮', 'apply_auto_kernel')
    t = t.replace(a, '            mVideoTrackBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);   // tk：含自动', 1)

    # 手动选回「自动」时清掉上一轮的记忆，让它重新从 EXO 试
    a = '                                    mPlayerConfig.put("pl", thisPlayType);'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：选择回写', 'apply_auto_kernel')
    t = t.replace(a, a + L
                  + '                                    if (thisPlayType == 4) mPlayerConfig.put("tkAuto", "");   // tk：重选自动 = 重新从 EXO 试', 1)
    write_text(vc, t)

    # ⑦ 直播四档同样落到自动
    lm = jp('app/src/main/java/com/github/tvbox/osc/bean/LivePlayerManager.java')
    t = read_text(lm)
    a = '                    playerConfig.put("pl", 3);   // tk：IJK 已并入 MPV（硬/软由 ijk 档位控制）'
    if t.count(a) != 2:
        fail('自动内核锚点丢失：直播档位', 'apply_auto_kernel')
    t = t.replace(a, '                    playerConfig.put("pl", 4);   // tk：自动（EXO 优先，失败换 MPV）')

    a = '                    playerConfig.put("pl", 3);   // tk：EXO 退为隐形兜底'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：直播软解档', 'apply_auto_kernel')
    t = t.replace(a, '                    playerConfig.put("pl", 4);   // tk：自动', 1)

    a = 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 3))'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：直播默认值', 'apply_auto_kernel')
    t = t.replace(a, 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 4))', 1)

    a = ('        if (tvboxMpvOk()) return 3;' + L
         + '        return 2;')
    if t.count(a) != 1:
        fail('自动内核锚点丢失：直播换核', 'apply_auto_kernel')
    t = t.replace(a, ('        if (tvboxMpvOk()) return 4;' + L
                      + '        return 2;'), 1)
    write_text(lm, t)

    log('   + 自动内核：列表只留「自动」，默认 EXO，起播失败自动换 MPV 并记住这条源')


def apply_version_code():
    """versionCode 改成 UTC 日期数字（YYYYMMDD）。同日重复跑幂等。"""
    g = jp('app/build.gradle')
    t = read_text(g)
    vc = time.strftime('%Y%m%d', time.gmtime())
    m = re.search(r'versionCode\s+(\d+)', t)
    if not m:
        fail('build.gradle 里找不到 versionCode', 'apply_version_code')
    if m.group(1) == vc:
        log('versionCode 已是 %s（同日幂等），跳过' % vc)
        return
    t = t.replace(m.group(0), 'versionCode %s' % vc, 1)
    write_text(g, t)
    log('versionCode %s → %s（versionName 仍由 workflow 写成构建时间）' % (m.group(1), vc))


def apply_about_version():
    """关于对话框加两行：真实版本号 + 上次崩溃记录（后者默认隐藏）。"""
    L = chr(10)
    lay = jp('app/src/main/res/layout/dialog_about.xml')
    x = read_text(lay)
    if 'tkAboutVer' not in x:
        inp = '        android:textSize="@dimen/ts_24" />' + L + L + '</LinearLayout>'
        add = ('        android:textSize="@dimen/ts_24" />' + L + L
               + '    <TextView' + L
               + '        android:id="@+id/tkAboutVer"' + L
               + '        android:layout_width="match_parent"' + L
               + '        android:layout_height="wrap_content"' + L
               + '        android:layout_marginTop="@dimen/vs_20"' + L
               + '        android:text=""' + L
               + '        android:textColor="@color/dialog_text_primary"' + L
               + '        android:textSize="@dimen/ts_24" />' + L + L
               + '    <TextView' + L
               + '        android:id="@+id/tkAboutCrash"' + L
               + '        android:layout_width="match_parent"' + L
               + '        android:layout_height="wrap_content"' + L
               + '        android:layout_marginTop="@dimen/vs_10"' + L
               + '        android:lineSpacingMultiplier="1.2"' + L
               + '        android:maxLines="7"' + L
               + '        android:textColor="#FFFF9E9E"' + L
               + '        android:textSize="@dimen/ts_20"' + L
               + '        android:visibility="gone" />' + L + L
               + '</LinearLayout>')
        x = x.replace(inp, add, 1)
        write_text(lay, x)
        log('关于对话框新增两行：版本号 / 上次崩溃（崩溃行默认隐藏）')
    else:
        log('关于对话框已有版本行，跳过布局')

    t = read_text(jp('app/src/main/java/com/github/tvbox/osc/ui/dialog/AboutDialog.java'))
    if 'tkBindInfo' in t:
        log('AboutDialog 已绑定版本信息，跳过')
        return
    old = ('public class AboutDialog extends BaseDialog {' + L + L
           + '    public AboutDialog(@NonNull @NotNull Context context) {' + L
           + '        super(context);' + L
           + '        setContentView(R.layout.dialog_about);' + L
           + '    }' + L
           + '}')
    new = ('public class AboutDialog extends BaseDialog {' + L + L
           + '    public AboutDialog(@NonNull @NotNull Context context) {' + L
           + '        super(context);' + L
           + '        setContentView(R.layout.dialog_about);' + L
           + '        tkBindInfo();' + L
           + '    }' + L + L
           + '    // tk：把「真实构建版本」和「上次崩溃」写进关于对话框' + L
           + '    private void tkBindInfo() {' + L
           + '        try {' + L
           + '            android.widget.TextView v = findViewById(R.id.tkAboutVer);' + L
           + '            String ver = "";' + L
           + '            try {' + L
           + '                android.content.pm.PackageInfo pi = getContext().getPackageManager()' + L
           + '                        .getPackageInfo(getContext().getPackageName(), 0);' + L
           + '                if (pi != null && pi.versionName != null) ver = pi.versionName;' + L
           + '            } catch (Throwable ignored) {' + L
           + '            }' + L
           + '            if (v != null) v.setText("NZ 版本 " + ver);' + L
           + '            android.widget.TextView c = findViewById(R.id.tkAboutCrash);' + L
           + '            if (c != null) {' + L
           + '                String crash = com.github.tvbox.osc.util.TkCrash.read(getContext());' + L
           + '                if (crash != null && crash.length() > 0) {' + L
           + '                    c.setVisibility(android.view.View.VISIBLE);' + L
           + '                    c.setText("上次崩溃（截图反馈即可）' + chr(92) + 'n" + crash);' + L
           + '                } else {' + L
           + '                    c.setVisibility(android.view.View.GONE);' + L
           + '                }' + L
           + '            }' + L
           + '        } catch (Throwable ignored) {' + L
           + '        }' + L
           + '    }' + L
           + '}')
    t = t.replace(old, new, 1)
    if 'tkBindInfo' not in t:
        fail('AboutDialog 结构锚点未命中', 'apply_about_version')
    write_text(jp('app/src/main/java/com/github/tvbox/osc/ui/dialog/AboutDialog.java'), t)
    log('AboutDialog 已绑定版本 / 崩溃记录')


def apply_update():
    """23 在线更新：关于页加「检查更新」入口，生成 TkUpdater（对比版本→确认→主备链路下载→安装）。
    版本号与主/备两条 APK 链接在脚本头部内置，直接打包进 APP，不依赖外部清单。手动触发，不弹窗打扰。"""
    L = chr(10)

    def _js(s):
        # 注入 Java 字符串字面量：转义反斜杠、双引号、换行，避免链接/说明里的特殊字符破坏代码
        return str(s).replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n')

    code = str(UPDATE_VERSION_CODE).strip() or '0'
    updater = (TK_UPDATER_JAVA
               .replace('%UPDATE_VERSION_CODE%', code)
               .replace('%UPDATE_VERSION_NAME%', _js(UPDATE_VERSION_NAME))
               .replace('%UPDATE_NOTE%', _js(UPDATE_NOTE))
               .replace('%UPDATE_APK_URL%', _js(UPDATE_APK_URL.strip()))
               .replace('%UPDATE_BACKUP_URL%', _js(UPDATE_BACKUP_URL.strip())))
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkUpdater.java'), updater)

    # 2) 关于布局加一个入口 TextView
    lay = jp('app/src/main/res/layout/dialog_about.xml')
    x = read_text(lay)
    if 'tkAboutUpdate' not in x:
        btn = ('    <TextView' + L
               + '        android:id="@+id/tkAboutUpdate"' + L
               + '        android:layout_width="match_parent"' + L
               + '        android:layout_height="wrap_content"' + L
               + '        android:layout_marginTop="@dimen/vs_20"' + L
               + '        android:padding="@dimen/vs_10"' + L
               + '        android:gravity="center"' + L
               + '        android:text="检查更新"' + L
               + '        android:textColor="@color/dialog_text_primary"' + L
               + '        android:textSize="@dimen/ts_24" />' + L + L
               + '</LinearLayout>')
        if '</LinearLayout>' not in x:
            fail('关于布局锚点丢失：</LinearLayout>', 'apply_update')
        x = x.replace('</LinearLayout>', btn, 1)
        write_text(lay, x)
        log('关于对话框新增「检查更新」入口')
    else:
        log('关于对话框已有更新入口，跳过布局')

    # 3) AboutDialog 绑定点击事件
    dg = jp('app/src/main/java/com/github/tvbox/osc/ui/dialog/AboutDialog.java')
    t = read_text(dg)
    if 'tkBindUpdate' not in t:
        a = 'setContentView(R.layout.dialog_about);'
        if a not in t:
            fail('AboutDialog 锚点丢失：setContentView', 'apply_update')
        t = t.replace(a, a + L + '        tkBindUpdate();', 1)
        method = (L + '    // tk：「检查更新」入口 → TkUpdater 在线检测新版本' + L
                  + '    private void tkBindUpdate() {' + L
                  + '        try {' + L
                  + '            android.widget.TextView b = findViewById(R.id.tkAboutUpdate);' + L
                  + '            if (b != null) {' + L
                  + '                b.setOnClickListener(new android.view.View.OnClickListener() {' + L
                  + '                    @Override' + L
                  + '                    public void onClick(android.view.View v) {' + L
                  + '                        com.github.tvbox.osc.util.TkUpdater.check(getContext());' + L
                  + '                    }' + L
                  + '                });' + L
                  + '            }' + L
                  + '        } catch (Throwable ignored) {' + L
                  + '        }' + L
                  + '    }')
        idx = t.rstrip().rfind('}')
        if idx < 0:
            fail('AboutDialog 找不到类结尾', 'apply_update')
        t = t[:idx] + method + L + t[idx:]
        write_text(dg, t)
        log('AboutDialog 已绑定「检查更新」')
    else:
        log('AboutDialog 已绑定更新入口，跳过')

    # 4) 产物自检
    up = read_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkUpdater.java'))
    for key in ('public static void check', 'startDownload', 'install(', 'FileProvider', 'ACTION_VIEW'):
        if key not in up:
            fail('TkUpdater 生成异常：缺 ' + key, 'apply_update')
    log('在线更新：关于页手动检查 → 对比版本号 → 确认后后台下载 APK → 调系统安装')


def apply_network_ua():
    """网络层加固（U116 起只做两件事，UA 相关一律不碰）：
    1) 两条 client 分支显式连接失败重试；
    2) 订阅/集合文本剥 UTF-8 BOM。
    不动 UA（上游 ApiConfig 自带 okhttp/3.15、IJK 自带 Chrome 串、影视源 header 原样透传）。"""
    L = chr(10)

    # ---- 1) OkHttp.java：连接失败重试（始终保留）----
    oh = jp('app/src/main/java/com/github/catvod/net/OkHttp.java')
    t = read_text(oh)
    if 'retryOnConnectionFailure(true)' not in t:
        b1 = 'return client = base.newBuilder().dns(dns()).build();'
        if b1 not in t:
            fail('OkHttp 锚点丢失：base client 分支', 'apply_network_ua')
        t = t.replace(b1, 'return client = base.newBuilder().dns(dns()).retryOnConnectionFailure(true).build();', 1)

        b2 = '        setOkHttpSsl(builder);'
        if b2 not in t:
            fail('OkHttp 锚点丢失：裸 builder SSL', 'apply_network_ua')
        t = t.replace(b2, '        builder.retryOnConnectionFailure(true);' + L + b2, 1)
        write_text(oh, t)
        log('OkHttp 已加连接失败重试')
    else:
        log('OkHttp 连接重试已存在，跳过')

    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')

    # ---- 2) 订阅文本剥 UTF-8 BOM（﻿），防带 BOM 的源解析卡壳 ----
    b = read_text(ac)
    changed_bom = False
    f1 = '    public static String FindResult(String json, String configKey) {' + L + '        String content = json;'
    f1n = ('    public static String FindResult(String json, String configKey) {' + L
           + '        String content = json == null ? "" : json.replace("\\ufeff", "");')
    if f1 in b:
        b = b.replace(f1, f1n, 1)
        changed_bom = True
    elif 'json.replace("\\ufeff"' not in b:
        fail('ApiConfig 锚点丢失：FindResult 入口', 'apply_network_ua')

    f2 = '        String trimContent = content.trim();'
    f2n = '        String trimContent = content.replace("\\ufeff", "").trim();'
    if f2 in b:
        b = b.replace(f2, f2n, 1)
        changed_bom = True
    elif 'content.replace("\\ufeff", "").trim()' not in b:
        fail('ApiConfig 锚点丢失：trimJsonObject', 'apply_network_ua')

    if changed_bom:
        write_text(ac, b)
        log('订阅文本已加 BOM 剥离（FindResult + trimJsonObject）')
    else:
        log('BOM 剥离已存在，跳过')


def apply_timeout_tune():
    """超时均衡调优（只调壳层 HTTP / 起播兜底，不动播放器内部分片重试与下载链路）：
    - 解析取播放地址 15s -> 18s，慢源多给一点空间；
    - 起播兜底 20s -> 15s（死线路更快换线）；
    - catvod OkHttp：只把建连压到 10s（域名不通就快点判死）；读/写保持上游 30s 不动
      （U115：之前把读超时压到 15s，慢解析站回包过慢会被提前掐断，表现就是"解析失败"）。"""
    L = chr(10)

    # 1) PlayFragment 两个起播/解析超时常量
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    p = read_text(pf)
    ch = False
    old_r = 'private static final long RESOLVE_PLAY_URL_TIMEOUT_MS = 15 * 1000L;'
    new_r = 'private static final long RESOLVE_PLAY_URL_TIMEOUT_MS = 18 * 1000L;'
    if old_r in p:
        p = p.replace(old_r, new_r, 1); ch = True
    elif new_r not in p:
        fail('超时锚点丢失：RESOLVE_PLAY_URL_TIMEOUT_MS', 'apply_timeout_tune')
    old_s = 'private static final long SWITCH_LINE_PLAY_TIMEOUT_MS = 20 * 1000L;'
    new_s = 'private static final long SWITCH_LINE_PLAY_TIMEOUT_MS = 15 * 1000L;'
    if old_s in p:
        p = p.replace(old_s, new_s, 1); ch = True
    elif new_s not in p and 'SWITCH_LINE_PLAY_TIMEOUT_MS = 22 * 1000L' not in p:
        fail('超时锚点丢失：SWITCH_LINE_PLAY_TIMEOUT_MS', 'apply_timeout_tune')
    if ch:
        write_text(pf, p)

    # 2) catvod OkHttp 全局超时：拆建连 / 读写
    oh = jp('app/src/main/java/com/github/catvod/net/OkHttp.java')
    o = read_text(oh)
    if 'CONNECT_TIMEOUT' not in o:
        old_c = '    private static final long TIMEOUT = TimeUnit.SECONDS.toMillis(30);'
        new_c = ('    private static final long CONNECT_TIMEOUT = TimeUnit.SECONDS.toMillis(10);' + L
                 + '    private static final long READ_TIMEOUT = TimeUnit.SECONDS.toMillis(30);' + L
                 + '    private static final long WRITE_TIMEOUT = TimeUnit.SECONDS.toMillis(30);')
        if old_c not in o:
            fail('OkHttp 锚点丢失：TIMEOUT 常量', 'apply_timeout_tune')
        o = o.replace(old_c, new_c, 1)

        old_b = '.connectTimeout(TIMEOUT, TimeUnit.MILLISECONDS).readTimeout(TIMEOUT, TimeUnit.MILLISECONDS).writeTimeout(TIMEOUT, TimeUnit.MILLISECONDS)'
        new_b = '.connectTimeout(CONNECT_TIMEOUT, TimeUnit.MILLISECONDS).readTimeout(READ_TIMEOUT, TimeUnit.MILLISECONDS).writeTimeout(WRITE_TIMEOUT, TimeUnit.MILLISECONDS)'
        if old_b not in o:
            fail('OkHttp 锚点丢失：裸 builder 超时', 'apply_timeout_tune')
        o = o.replace(old_b, new_b, 1)

        old_n = '        return noRedirect(TIMEOUT);'
        new_n = '        return noRedirect(READ_TIMEOUT);'
        if old_n in o:
            o = o.replace(old_n, new_n, 1)
        write_text(oh, o)
    log('超时均衡：解析 18s / 起播兜底 15s；HTTP 建连 10s、读写 30s（上游值）')


def apply_fast_start_play():
    """起播提速（只动「首帧等待」和「死线路切换」，不碰解码、比例、线路顺序）：
    1) IJK 点播分支：analyzeduration 1s、probesize 1MB —— 上游没设，ffmpeg 默认要探 5s/5MB，
       这一段纯粹是开播前干等，收紧后首帧更快；解码路径完全不变。
    2) Exo 缓冲水位：10s/25s/1s/1.5s -> 8s/20s/0.5s/1s —— 起播只需攒 0.5s 数据就出画面。
    3) 起播兜底 22s -> 15s —— 线路已经死了(不等报错、一直转圈)时，快 7s 换下一条。"""
    L = chr(10)

    # ---- 1) IJK 点播分支起播探测 ----
    ip = jp('app/src/main/java/com/github/tvbox/osc/player/IjkMediaPlayer.java')
    it = read_text(ip)
    if 'tkFastStartIjk' not in it:
        a = '            mMediaPlayer.setOption(tv.danmaku.ijk.media.player.IjkMediaPlayer.OPT_CATEGORY_CODEC, "threads", "2");'
        if it.count(a) != 1:
            fail('IJK 起播锚点丢失（点播 threads=2）', 'apply_fast_start_play')
        it = it.replace(a, a + L +
            '            // tkFastStartIjk：起播只探测 1s / 1MB（默认 5s/5MB），首帧更快（解码路径不变）' + L +
            '            mMediaPlayer.setOption(tv.danmaku.ijk.media.player.IjkMediaPlayer.OPT_CATEGORY_FORMAT, "analyzeduration", 1000 * 1000);' + L +
            '            mMediaPlayer.setOption(tv.danmaku.ijk.media.player.IjkMediaPlayer.OPT_CATEGORY_FORMAT, "probesize", 1024 * 1000);', 1)
        write_text(ip, it)
        log('起播提速：IJK 点播探测 1s / 1MB')
    else:
        log('起播提速：IJK 已注入，跳过')

    # ---- 2) 起播兜底超时 ----
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    pt = read_text(pf)
    o22 = 'private static final long SWITCH_LINE_PLAY_TIMEOUT_MS = 22 * 1000L;'
    n15 = 'private static final long SWITCH_LINE_PLAY_TIMEOUT_MS = 15 * 1000L;'
    if o22 in pt:
        write_text(pf, pt.replace(o22, n15, 1))
        log('起播提速：起播兜底 22s -> 15s（解析超时仍 18s 不动）')
    elif n15 in pt:
        log('起播提速：起播兜底已是 15s，跳过')
    else:
        fail('起播兜底锚点丢失（既不是 22s 也不是 15s）', 'apply_fast_start_play')


def apply_runtime_hardening():
    """两处运行时加固（U120）：
    1) 订阅/直播配置解析失败时带上真实原因（异常类型 + 前 60 字），
       不再只给一句「配置解析失败」，方便一眼判断是返回了网页、空内容还是 JSON 坏了；
    2) 播放控制栏离开窗口时清空延迟任务队列（自动隐藏/长按/双击共 20 余处 postDelayed），
       避免退出播放页后回调打到已销毁的视图。"""
    L = chr(10)

    # ---- 1) 配置解析失败：把原因带进提示 ----
    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    a = read_text(ac)
    if 'tkCfgWhy' not in a:
        old = '                    callback.error("配置解析失败");'
        if a.count(old) != 1:
            fail('配置失败提示锚点丢失（找到 %d 处）' % a.count(old), 'apply_runtime_hardening')
        new = ('                    /* tkCfgWhy：带上真实原因，别再只报「配置解析失败」 */' + L +
               '                    String tkWhy = th.getMessage();' + L +
               '                    callback.error("配置解析失败：" + th.getClass().getSimpleName()' + L +
               '                            + (tkWhy == null ? "" : (" " + (tkWhy.length() > 60 ? tkWhy.substring(0, 60) : tkWhy))));')
        write_text(ac, a.replace(old, new, 1))
        log('配置解析失败：提示里带上了异常类型与原因')
    else:
        log('  = 配置失败原因提示已存在，跳过')

    # ---- 3) 配置内容体检：源返回网页/错误页/空内容时，自动回退上次成功的缓存 ----
    a2 = read_text(ac)
    if 'tkConfigOk' not in a2:
        helper = ('    /** tkConfigOk：拿回来的东西是不是一份配置。网页、错误页、空内容、被截断的 JSON 都不算。 */' + L +
                  '    private static boolean tkConfigOk(String body) {' + L +
                  '        if (body == null) return false;' + L +
                  '        String s = body.trim();' + L +
                  '        if (s.length() < 2) return false;' + L +
                  "        return s.charAt(0) == '{' && s.charAt(s.length() - 1) == '}';" + L +
                  '    }' + L + L)
        anchor_h = '    private interface ConfigFetchCallback {'
        if a2.count(anchor_h) != 1:
            fail('配置体检 helper 锚点丢失', 'apply_runtime_hardening')
        a2 = a2.replace(anchor_h, helper + anchor_h, 1)

        # 点播配置
        old1 = ('            public void success(String json) {' + L +
                '                try {' + L +
                '//                            LOG.longI("echo-ConfigJson", json);')
        if a2.count(old1) != 1:
            fail('点播配置 success 锚点丢失', 'apply_runtime_hardening')
        new1 = ('            public void success(String json) {' + L +
                '                try {' + L +
                '                    // tkBadConfig：源返回的不是配置（网页/错误页/空内容）→ 优先用上次成功的缓存，不白屏' + L +
                '                    if (!tkConfigOk(json)) {' + L +
                '                        if (cache.exists()) {' + L +
                '                            try {' + L +
                '                                String tkCached = readConfigFile(cache);' + L +
                '                                clearApiLinesIfUnmatched(apiUrl);' + L +
                '                                parseJson(apiUrl, tkCached);' + L +
                '                                callback.success();' + L +
                '                                return;' + L +
                '                            } catch (Throwable ignored) {}' + L +
                '                        }' + L +
                '                        callback.error("源返回的不是配置（网页/错误页/空内容），订阅地址可能失效");' + L +
                '                        return;' + L +
                '                    }' + L +
                '//                            LOG.longI("echo-ConfigJson", json);')
        a2 = a2.replace(old1, new1, 1)

        # 直播配置
        old2 = ('            public void success(String json) {' + L +
                '                try {' + L +
                '                    parseLiveConfigContent(liveApiUrl, json);')
        if a2.count(old2) != 1:
            fail('直播配置 success 锚点丢失', 'apply_runtime_hardening')
        new2 = ('            public void success(String json) {' + L +
                '                try {' + L +
                '                    // tkBadLive：直播配置同样先体检，坏了就用上次缓存' + L +
                '                    if (!tkConfigOk(json)) {' + L +
                '                        if (live_cache.exists()) {' + L +
                '                            try {' + L +
                '                                parseLiveConfigContent(liveApiUrl, live_cache);' + L +
                '                                if (hasLiveConfigResult()) {' + L +
                '                                    loadedLiveConfigUrl = liveApiUrl;' + L +
                '                                    callback.success();' + L +
                '                                    return;' + L +
                '                                }' + L +
                '                            } catch (Throwable ignored) {}' + L +
                '                        }' + L +
                '                        callback.error("直播源返回的不是配置（网页/错误页/空内容）");' + L +
                '                        return;' + L +
                '                    }' + L +
                '                    parseLiveConfigContent(liveApiUrl, json);')
        a2 = a2.replace(old2, new2, 1)
        write_text(ac, a2)
        log('配置体检：内容不是 JSON 时自动回退上次缓存（点播 + 直播）')
    else:
        log('  = 配置体检已存在，跳过')

    # ---- 2) 控制栏退出时清空延迟任务 ----
    vc = jp(VOD)
    v = read_text(vc)
    if 'tkDetachClear' not in v:
        oldw = ('        super.onDetachedFromWindow();' + L +
                '        mHandler.removeCallbacks(myRunnable2);')
        if v.count(oldw) != 1:
            fail('控制栏 onDetachedFromWindow 锚点丢失（找到 %d 处）' % v.count(oldw), 'apply_runtime_hardening')
        neww = (oldw + L +
                '        // tkDetachClear：离开播放页时清掉全部延迟回调（自动隐藏/长按/双击/弹幕），' + L +
                '        // 否则回调会在视图销毁后继续执行，表现为偶发闪退或黑屏一瞬间。' + L +
                '        mHandler.removeCallbacksAndMessages(null);' + L +
                '        mmHandler.removeCallbacksAndMessages(null);')
        write_text(vc, v.replace(oldw, neww, 1))
        log('控制栏：退出时清空延迟任务队列（两个 Handler 都清）')
    else:
        log('  = 控制栏延迟任务清理已存在，跳过')


def apply_ad_default_off():
    """去广告（M3U8_PURIFY）出厂默认 = 关闭。
    脚本早前的「去广告默认开启」补丁、以及新注入的规则加载门，默认值都写成 true；
    这里在所有补丁落地之后统一翻成 false。设置页开关本身保留，用户想开随时手动开。"""
    root = jp('app/src/main/java')
    hit = 0
    for dirpath, _, files in os.walk(root):
        for fn in files:
            if not fn.endswith('.java'):
                continue
            fp = os.path.join(dirpath, fn)
            with open(fp, encoding='utf-8') as f:
                t = f.read()
            if 'HawkConfig.M3U8_PURIFY, true' not in t:
                continue
            t = t.replace('HawkConfig.M3U8_PURIFY, true', 'HawkConfig.M3U8_PURIFY, false')
            with open(fp, 'w', encoding='utf-8') as f:
                f.write(t)
            hit += 1
    log('去广告默认值：%d 个文件由「默认开」改为「默认关」（设置页开关保留）' % hit)

    # AdBlocker 取配置异常时的兜底也要跟着关，否则异常态仍按开启处理
    ab = jp('app/src/main/java/com/github/tvbox/osc/util/AdBlocker.java')
    if os.path.isfile(ab):
        with open(ab, encoding='utf-8') as f:
            t = f.read()
        old = ('            return Hawk.get(HawkConfig.M3U8_PURIFY, false);\n'
               '        } catch (Throwable ignored) {\n'
               '            return true;')
        new = ('            return Hawk.get(HawkConfig.M3U8_PURIFY, false);\n'
               '        } catch (Throwable ignored) {\n'
               '            return false;')
        if old in t:
            with open(ab, 'w', encoding='utf-8') as f:
                f.write(t.replace(old, new, 1))
            log('去广告：AdBlocker 异常兜底同步改为「关」')


def apply_crash_guard():
    """写 TkCrash.java，并在 App.onCreate 最靠前的位置装上（Hawk 初始化崩也能记下来）。"""
    L = chr(10)
    write_text(jp('app/src/main/java/com/github/tvbox/osc/util/TkCrash.java'), TK_CRASH_JAVA)
    t = read_text(jp('app/src/main/java/com/github/tvbox/osc/base/App.java'))
    if 'TkCrash.install' in t:
        log('App 已装崩溃留痕，跳过')
        return
    old = '    public void onCreate() {' + L + '        super.onCreate();'
    if old not in t:
        fail('App.onCreate 结构锚点未命中', 'apply_crash_guard')
    new = (old + L
           + '        com.github.tvbox.osc.util.TkCrash.install(this);' + L
           + '        // tk：上面这行必须留在最前面——Hawk/QuickJS 初始化崩了也要留痕')
    t = t.replace(old, new, 1)
    write_text(jp('app/src/main/java/com/github/tvbox/osc/base/App.java'), t)
    log('App.onCreate 已装崩溃留痕（异常照旧抛给系统，只是先写一份记录）')


def apply_detail_btn_row():
    """详情页按钮行：6 格等分父宽。

    原来 5 个固定 120mm + 一个自适应「下载」，整行 wrap_content，总宽超过信息区右边界，
    「下载」的圆角粉底右边被父容器裁掉一截（实机图里看到的缺口就是这个）。
    现在改成：容器 match_parent，6 个按钮 0dp + weight 1 —— 屏幕多宽都均分，永不溢出。
    """
    L = chr(10)
    lay = jp('app/src/main/res/layout/activity_detail.xml')
    x = read_text(lay)
    ids = ['tvPlay', 'tvQuickSearch', 'tvDesc', 'tvCollect', 'tvChangeSource', 'tvDownload']
    k = x.find('@+id/tvPlay"')
    if k < 0:
        fail('详情页按钮行锚点丢失：tvPlay', 'apply_detail_btn_row')

    def _seg(txt, bid):
        p = txt.find('@+id/%s"' % bid)
        if p < 0:
            fail('详情页按钮丢失：%s' % bid, 'apply_detail_btn_row')
        st = txt.rfind('<TextView', 0, p)
        en = txt.find('/>', p) + 2
        return st, en, txt[st:en]

    st, en, seg = _seg(x, 'tvDownload')
    if 'android:layout_weight="1"' in seg and 'android:layout_width="0dp"' in seg:
        log('详情页按钮行已是等分，跳过')
        return

    box = x.rfind('<LinearLayout', 0, k)
    head_end = x.find('>', box)
    head = x[box:head_end]
    if 'android:orientation="horizontal"' not in head:
        fail('详情页按钮行不是水平容器', 'apply_detail_btn_row')
    if 'android:layout_width="wrap_content"' in head:
        head2 = head.replace('android:layout_width="wrap_content"',
                             'android:layout_width="match_parent"', 1)
        x = x[:box] + head2 + x[head_end:]
        log('按钮行容器：wrap_content → match_parent')

    for bid in ids:
        st, en, seg = _seg(x, bid)
        seg = re.sub(r'android:layout_width="[^"]*"', 'android:layout_width="0dp"', seg, count=1)
        if 'android:layout_weight' not in seg:
            seg = seg.replace('android:layout_width="0dp"',
                              'android:layout_width="0dp"' + L
                              + '                        android:layout_weight="1"', 1)
        # 「下载」以前靠 minWidth+左右 padding 自适应，等分后这两个属性没意义，整行去掉
        seg = re.sub(r'\n\s*android:(?:minWidth|paddingLeft|paddingRight)="[^"]*"', '', seg)
        x = x[:st] + seg + x[en:]
    write_text(lay, x)
    log('详情页按钮行：6 格等分父宽（下载粉底不再被裁）')

    # 复核：六个按钮都必须是 0dp + weight 1
    y = read_text(lay)
    for bid in ids:
        _, _, s = _seg(y, bid)
        if 'android:layout_width="0dp"' not in s or 'android:layout_weight="1"' not in s:
            fail('等分未落地：%s' % bid, 'apply_detail_btn_row')


# ================================================================ U79：分屏保活 + 竖屏 9 格
def apply_split_keepalive():
    """① 分屏/窗口尺寸变化不再重建 Activity（页面不丢、播放页保留）
       ② BaseActivity 收到尺寸变化时重算 mm 基准（否则半屏里全是超大元素）
       ③ PlayFragment 失焦不暂停：来短信自动分屏、切别的 App 时视频继续播
    """
    L = chr(10)
    want = ('android:configChanges="orientation|screenSize|smallestScreenSize|'
            'screenLayout|keyboardHidden|uiMode"')
    mf = jp('app/src/main/AndroidManifest.xml')
    x = read_text(mf)
    if 'smallestScreenSize' in x:
        log('manifest 已声明 smallestScreenSize，跳过')
    else:
        def _fix(m):
            tag = m.group(0)
            if 'android:configChanges=' in tag:
                return re.sub(r'android:configChanges="[^"]*"', want, tag, count=1)
            return tag.replace('<activity', '<activity ' + want, 1)
        x2 = re.sub(r'<activity\b[^>]*>', _fix, x, flags=re.S)
        write_text(mf, x2)
        log('manifest：%d 处 activity 已声明 configChanges（分屏不再重建）'
            % x2.count('android:configChanges='))

    ba = read_text(jp('app/src/main/java/com/github/tvbox/osc/base/BaseActivity.java'))
    if 'onConfigurationChanged' in ba:
        log('BaseActivity 已有 onConfigurationChanged，跳过')
    else:
        a = '    @Override' + L + '    public void onWindowFocusChanged(boolean hasFocus) {'
        if a not in ba:
            fail('BaseActivity 锚点丢失：onWindowFocusChanged', 'apply_split_keepalive')
        ins = ('    @Override' + L
               + '    public void onConfigurationChanged(android.content.res.Configuration newConfig) {' + L
               + '        super.onConfigurationChanged(newConfig);' + L
               + '        // tk：分屏 / 窗口尺寸变化不再重建页面，这里把 mm 基准按新窗口重算一遍' + L
               + '        // 这里不能判断 shouldRefreshAutoSize：分屏是「必须重算」，' + L
               + '        // 否则搜索页/详情页/历史页仍按整屏 mm 算，半屏里会整片溢出' + L
               + '        refreshAutoSize();' + L
               + '        scheduleRefreshAutoSize();' + L
               + '    }' + L + L + a)
        ba = ba.replace(a, ins, 1)
        write_text(jp('app/src/main/java/com/github/tvbox/osc/base/BaseActivity.java'), ba)
        log('BaseActivity：新增 onConfigurationChanged → 重算 mm 基准')

    pf_path = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    pf = read_text(pf_path)
    old = ('    @Override' + L
           + '    public void onPause() {' + L
           + '        super.onPause();' + L
           + '        if (mVideoView != null && !exitingPreview && !hasAudioOnlyPlayback()) {' + L
           + '            mVideoView.pause();' + L
           + '        }' + L
           + '    }')
    # 上一版是「整段删掉暂停」，结果是按 Home 回桌面后没画面却一直响（退后台不销毁、onDestroyView 不触发）。
    # 现在只保留分屏保活，其余（回桌面/锁屏/切应用）一律暂停。
    prev = ('    @Override' + L
            + '    public void onPause() {' + L
            + '        super.onPause();' + L
            + '        // tkSplitKeepPlaying：分屏 / 来短信自动分屏 / 切到别的应用时不再暂停，' + L
            + '        // 画面和声音继续。从播放页真正退出仍走 onDestroyView 释放，不影响「退出即停」。' + L
            + '    }')
    new = ('    @Override' + L
           + '    public void onPause() {' + L
           + '        super.onPause();' + L
           + '        // tkBgPause：只有「分屏 / 多窗口」才继续播（来短信自动分屏、手动分屏都算）；' + L
           + '        // 按 Home 回桌面、锁屏、切到别的应用一律暂停 —— 这几种情况 Activity 只退后台、' + L
           + '        // 不销毁，onDestroyView 不会触发，不在这里暂停就是「桌面没画面却一直响」。' + L
           + '        if (mVideoView == null) return;' + L
           + '        boolean tkMulti = false;' + L
           + '        try {' + L
           + '            // 注意：isInMultiWindowMode() 是 Activity 的方法，Fragment 里没有，' + L
           + '            // 必须经 getActivity() 调，直接写会编译报 cannot find symbol。' + L
           + '            android.app.Activity tkAct = getActivity();' + L
           + '            tkMulti = tkAct != null' + L
           + '                    && android.os.Build.VERSION.SDK_INT >= android.os.Build.VERSION_CODES.N' + L
           + '                    && tkAct.isInMultiWindowMode();' + L
           + '        } catch (Throwable ignored) {' + L
           + '        }' + L
           + '        if (tkMulti) return;' + L
           + '        // 上游原本对「纯音频内容（只有音轨没有视频轨）」放过不暂停，' + L
           + '        // 有些源只解析出音轨时会被误判成这类，表现同样是「没画面一直响」，这里一律暂停。' + L
           + '        try {' + L
           + '            mVideoView.pause();' + L
           + '        } catch (Throwable ignored) {' + L
           + '        }' + L
           + '    }')
    bad = ('    @Override' + L
           + '    public void onPause() {' + L
           + '        super.onPause();' + L
           + '        // tkBgPause：只有「分屏 / 多窗口」才继续播（来短信自动分屏、手动分屏都算）；' + L)
    if 'tkBgPause' in pf and 'tkAct.isInMultiWindowMode()' not in pf:
        i = pf.find('    @Override' + L + '    public void onPause() {')
        k = pf.find('    }', pf.find('tkMulti = android.os.Build.VERSION', i))
        k = pf.find(L + '    }', k) + len(L + '    }')
        if i < 0 or k < len(L + '    }'):
            fail('PlayFragment.onPause 旧块定位失败', 'apply_split_keepalive')
        pf = pf[:i] + new + pf[k:]
        write_text(pf_path, pf)
        log('PlayFragment：修掉 isInMultiWindowMode 编译错误（Fragment 需经 getActivity 调用）')
    elif 'tkBgPause' in pf:
        log('PlayFragment 已按「分屏保活、后台暂停」处理，跳过')
    elif 'tkSplitKeepPlaying' in pf:
        if prev not in pf:
            fail('PlayFragment.onPause 旧注入块未命中', 'apply_split_keepalive')
        pf = pf.replace(prev, new, 1)
        write_text(pf_path, pf)
        log('PlayFragment：旧版「无条件不暂停」→ 改为分屏保活、回桌面暂停')
    elif old in pf:
        pf = pf.replace(old, new, 1)
        write_text(pf_path, pf)
        log('PlayFragment：分屏保活 + 回桌面暂停')
    else:
        fail('PlayFragment.onPause 锚点丢失', 'apply_split_keepalive')


PORTRAIT_METHOD = '''    private void updatePortraitMenu(boolean isPortrait) {
        if (isPortrait) {
            // tk：竖屏只留 9 格 —— 上集 / 下集 / 倍速 / 旋屏 / 投屏 / 字幕 / 弹幕 / 片头 / 片尾。
            // 片头片尾的 00:00 槽必须和汉字一起显隐：上游只把汉字 GONE 掉、槽还留着，
            // 竖屏就只剩两个 00:00 —— 这就是「四个汉字不显示」的真凶。
            mParseRoot.setVisibility(GONE);
            mPlayLabel.setVisibility(GONE);
            mPlayrefresh.setVisibility(GONE);
            mPlayerScaleBtn.setVisibility(GONE);
            mPlayerIJKBtn.setVisibility(GONE);
            mPlayerBtn.setVisibility(GONE);
            mPlayerTimeStartEndText.setVisibility(GONE);
            mPlayerTimeResetBtn.setVisibility(GONE);
            mAudioTrackBtn.setVisibility(GONE);
            mVideoTrackBtn.setVisibility(GONE);
            mDanmuSearchUiBtn.setVisibility(GONE);
            mScreenDisplay.setVisibility(GONE);
            if (mPlayerRetry != null) mPlayerRetry.setVisibility(GONE);   // tk：竖屏 9 格不含重播
            mPlayerSpeedBtn.setVisibility(VISIBLE);
            mPlayerTimeStartBtn.setVisibility(VISIBLE);
            mPlayerTimeSkipBtn.setVisibility(VISIBLE);
            tkSetSlotVisible(R.id.tk_slot_start, true);
            tkSetSlotVisible(R.id.tk_slot_end, true);
            mCastBtn.setVisibility(VISIBLE);
            mZimuBtn.setVisibility(VISIBLE);
            mDanmuSettingBtn.setVisibility(VISIBLE);
            if (mLandscapePortraitBtn != null) mLandscapePortraitBtn.setVisibility(VISIBLE);
            return;
        }
        mParseRoot.setVisibility(showParse ? VISIBLE : GONE);
        mPlayrefresh.setVisibility(VISIBLE);
        mPlayerScaleBtn.setVisibility(VISIBLE);
        mPlayerBtn.setVisibility(VISIBLE);
        mPlayerTimeStartEndText.setVisibility(GONE);
        mPlayerTimeStartBtn.setVisibility(VISIBLE);
        mPlayerTimeSkipBtn.setVisibility(VISIBLE);
        mPlayerTimeResetBtn.setVisibility(VISIBLE);
        tkSetSlotVisible(R.id.tk_slot_start, true);
        tkSetSlotVisible(R.id.tk_slot_end, true);
        mZimuBtn.setVisibility(VISIBLE);
        mScreenDisplay.setVisibility(VISIBLE);
        mCastBtn.setVisibility(VISIBLE);
        mPlayerSpeedBtn.setVisibility(VISIBLE);
        if (mPlayerConfig != null) updatePlayerCfgView();
        updateDanmuBtn();
        updateDanmuSearchUiBtn();
    }

    // tk：片头/片尾的 00:00 槽和汉字必须一起显隐（竖屏只剩 00:00 就是这么来的）
    private void tkSetSlotVisible(int id, boolean visible) {
        try {
            android.view.View v = findViewById(id);
            if (v != null) v.setVisibility(visible ? VISIBLE : GONE);
        } catch (Throwable ignored) {
        }
    }
'''


def apply_portrait_bar():
    """竖屏底栏精简为 9 格 + 修掉「只剩 00:00 没有汉字」。"""
    L = chr(10)
    vc = read_text(jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java'))
    if 'tkSetSlotVisible' in vc:
        log('竖屏底栏已是 tk 版，跳过')
        return
    i0 = vc.find('    private void updatePortraitMenu(boolean isPortrait) {')
    if i0 < 0:
        fail('VodController 锚点丢失：updatePortraitMenu', 'apply_portrait_bar')
    i1 = vc.find(L + '    }' + L, i0)
    if i1 < 0:
        fail('updatePortraitMenu 结束锚点丢失', 'apply_portrait_bar')
    i1 += len(L + '    }' + L)
    vc = vc[:i0] + PORTRAIT_METHOD + vc[i1:]

    old = ('        boolean isPortraitNow = getResources().getConfiguration().orientation == Configuration.ORIENTATION_PORTRAIT;' + L
           + '        mDanmuSettingBtn.setVisibility(isPortraitNow ? GONE : VISIBLE);')
    new = '        mDanmuSettingBtn.setVisibility(VISIBLE);   // tk：竖屏也保留弹幕（9 格之一）'
    if old in vc:
        vc = vc.replace(old, new, 1)
        log('弹幕按钮：竖屏不再隐藏')
    else:
        fail('弹幕按钮竖屏隐藏锚点丢失', 'apply_portrait_bar')

    old2 = ('    private void updatePlayLabelVisibility() {' + L
            + '        if (mPlayLabel == null || mPlayBtnGroup == null) return;')
    new2 = ('    private void updatePlayLabelVisibility() {' + L
            + '        if (mPlayLabel == null || mPlayBtnGroup == null) return;' + L
            + '        if (getResources().getConfiguration().orientation == Configuration.ORIENTATION_PORTRAIT) {' + L
            + '            mPlayLabel.setVisibility(GONE);   // tk：竖屏不占位' + L
            + '            return;' + L
            + '        }')
    if old2 in vc:
        vc = vc.replace(old2, new2, 1)
    else:
        fail('updatePlayLabelVisibility 锚点丢失', 'apply_portrait_bar')

    old3 = '        showButton = width > 0 && height > 0 && (width <= height || shortVideo) && ScreenUtils.getSqrt(mActivity) < 10.0;'
    new3 = ('        showButton = isPortrait || (width > 0 && height > 0 && (width <= height || shortVideo) && ScreenUtils.getSqrt(mActivity) < 10.0);'
            + '   // tk：竖屏必显，保证能转回横屏')
    if old3 in vc:
        vc = vc.replace(old3, new3, 1)
    else:
        fail('旋屏按钮判定锚点丢失', 'apply_portrait_bar')

    write_text(jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java'), vc)
    log('竖屏底栏：9 格（上集/下集/倍速/旋屏/投屏/字幕/弹幕/片头/片尾），片头尾汉字随槽一起显示')


def apply_more_dialog():
    """竖屏「更多」弹窗：复用被隐藏按钮自身监听（performClick），不重写业务逻辑。"""
    vc = read_text(jp(VOD))
    if 'mPlayerMoreBtn' in vc:
        log('更多弹窗：已存在，跳过')
        return

    a = '    public TextView mPlayerTimeResetBtn;'
    if a not in vc: fail('成员变量锚点丢失', 'apply_more_dialog')
    vc = vc.replace(a, a + '\n    public TextView mPlayerMoreBtn;', 1)

    b = '        mPlayerTimeResetBtn = findViewById(R.id.play_time_reset);'
    if b not in vc: fail('findViewById 锚点丢失', 'apply_more_dialog')
    vc = vc.replace(b, b +
        '\n        mPlayerMoreBtn = findViewById(R.id.play_more);' +
        '\n        if (mPlayerMoreBtn != null) mPlayerMoreBtn.setOnClickListener(new OnClickListener() {' +
        '\n            @Override' +
        '\n            public void onClick(View v) { tkShowMoreDialog(); }' +
        '\n        });', 1)

    method = (
        '    // tk：竖屏「更多」弹窗：复用被隐藏按钮自身的点击监听（performClick），不重写业务逻辑\n'
        '    private void tkShowMoreDialog() {\n'
        '        try {\n'
        '            final View[] targets = new View[]{mPlayrefresh, mPlayerBtn, mPlayerIJKBtn,\n'
        '                    mPlayerTimeResetBtn, mAudioTrackBtn, mVideoTrackBtn};\n'
        '            String[] items = {"重播", "默认播放器", "硬解/软解", "重置片头片尾", "音轨", "视轨"};\n'
        '            new android.app.AlertDialog.Builder(getContext())\n'
        '                    .setTitle("更多")\n'
        '                    .setItems(items, new android.content.DialogInterface.OnClickListener() {\n'
        '                        @Override\n'
        '                        public void onClick(android.content.DialogInterface d, int which) {\n'
        '                            d.dismiss();\n'
        '                            View t = targets[which];\n'
        '                            if (t != null) t.performClick();\n'
        '                        }\n'
        '                    })\n'
        '                    .show();\n'
        '        } catch (Throwable ignored) {\n'
        '        }\n'
        '    }\n'
    )
    anchor_m = '    // tk：片头/片尾的 00:00 槽和汉字必须一起显隐（竖屏只剩 00:00 就是这么来的）'
    if anchor_m not in vc: fail('弹窗方法锚点丢失', 'apply_more_dialog')
    vc = vc.replace(anchor_m, method + anchor_m, 1)

    v_p = '            if (mLandscapePortraitBtn != null) mLandscapePortraitBtn.setVisibility(VISIBLE);'
    if v_p in vc:
        vc = vc.replace(v_p, v_p + '\n            mPlayerMoreBtn.setVisibility(VISIBLE);', 1)
    h_p = '        if (mPlayerConfig != null) updatePlayerCfgView();'
    if h_p in vc:
        vc = vc.replace(h_p, '        mPlayerMoreBtn.setVisibility(GONE);\n' + h_p, 1)

    write_text(jp(VOD), vc)
    log('更多弹窗：竖屏入口，弹窗收纳 重播/默认播放器/硬解/重置/音轨/视轨')


def apply_buffer_deep():
    """Exo 深缓冲档：20s/50s/1.5s/5s。
    只放宽存量与卡顿恢复门槛，不动解码、不动比例、不动 IJK。用于速度波动大的源。"""
    DEEP = '.setBufferDurationsMs(20_000, 50_000, 1_500, 5_000)'
    BASE = '.setBufferDurationsMs(15_000, 30_000, 1_000, 3_000)'
    olds = (BASE,
            '.setBufferDurationsMs(8_000, 20_000, 500, 1_000)',
            '.setBufferDurationsMs(10_000, 25_000, 1_000, 1_500)')
    hit = 0
    f1 = jp('player/src/main/java/xyz/doikki/videoplayer/exo/ExoMediaPlayer.java')
    t1 = read_text(f1)
    if DEEP in t1:
        log('Exo 深缓冲：播放器侧已是深档，跳过')
    else:
        for o in olds:
            if o in t1:
                t1 = t1.replace(o, DEEP)
                write_text(f1, t1)
                hit += 1
                break
        else:
            fail('Exo 深缓冲锚点丢失：ExoMediaPlayer 缓冲行', 'apply_buffer_deep')

    f2 = jp('app/src/main/java/com/github/tvbox/osc/player/ExoPlayer.java')
    t2 = read_text(f2)
    if DEEP in t2:
        log('Exo 深缓冲：主工程侧已是深档，跳过')
    else:
        replaced = False
        for o in olds:
            if o in t2:
                t2 = t2.replace(o, DEEP)
                replaced = True
                break
        if not replaced:
            pat = re.compile(r'\.setBufferDurationsMs\(\s*DefaultLoadControl\.DEFAULT_MIN_BUFFER_MS,\s*DefaultLoadControl\.DEFAULT_MAX_BUFFER_MS,\s*DefaultLoadControl\.DEFAULT_BUFFER_FOR_PLAYBACK_MS,\s*DefaultLoadControl\.DEFAULT_BUFFER_FOR_PLAYBACK_AFTER_REBUFFER_MS\)')
            t2, k = pat.subn(DEEP, t2)
            replaced = k > 0
        if not replaced:
            fail('Exo 深缓冲锚点丢失：ExoPlayer 缓冲行', 'apply_buffer_deep')
        write_text(f2, t2)
        hit += 1
    log('Exo 深缓冲：%d 处改为 20s/50s/1.5s/5s' % hit)


def _step(name, fn):
    """包一层：打印每步真实改动文件数/耗时；崩溃时把步名和堆栈写进 tk-step-fail.txt。"""
    t0 = time.time()
    s0 = _snap()
    log('▶ ' + name)
    try:
        fn()
    except SystemExit as e:
        code = getattr(e, 'code', None)
        print('  !! 步骤主动中止：%s（%s）' % (name, code if isinstance(code, str) else '原因见上'))
        raise
    except BaseException:
        tb = traceback.format_exc()
        print('  !! 步骤崩溃：%s' % name)
        print(tb)
        try:
            root = os.path.dirname(SRC.rstrip(os.sep))
            write_text(os.path.join(root, 'tk-step-fail.txt'),
                       'VER: %s\nSTEP: %s\n\n%s\n' % (VER, name, tb))
        except Exception:
            pass
        raise SystemExit(1)
    s1 = _snap()
    mod = sum(1 for k, v in s1.items() if k in s0 and s0[k] != v)
    new = sum(1 for k in s1 if k not in s0)
    dl = sum(1 for k in s0 if k not in s1)
    dt = time.time() - t0
    STEP_STATS.append((name, mod, new, dl, dt))
    log('  · 改 %d / 增 %d / 删 %d · %.2fs' % (mod, new, dl, dt))


def _self_fingerprint():
    """版本指纹：版本号 + 总行数 + md5 前 8 位。云端日志第一行就能对上文件。"""
    try:
        with open(__file__, 'rb') as f:
            data = f.read()
        return '%s · %d 行 · 指纹 %s' % (VER, data.count(b'\n') + 1, hashlib.md5(data).hexdigest()[:8])
    except Exception:
        return VER


def main():
    t_all = time.time()
    print('=' * 78)
    print('*** 脚本版本 %s ***' % _self_fingerprint())
    print('=' * 78)
    print('=== 底部菜单：图标 %s / 汉字 %s / 结构对齐 / 内核 Media3 ===' % (ICON_SIZE, TEXT_SIZE))
    print('源码：', SRC)
    if not os.path.isdir(SRC):
        fail('源码目录不存在或不是目录：%s' % SRC)
    if not os.path.isfile(jp('app/src/main/AndroidManifest.xml')):
        fail('没找到 app/src/main/AndroidManifest.xml，源码目录可能选错了：%s' % SRC)
    _step('write_icons', write_icons)
    _step('apply_layout', apply_layout)          # 底座：布局骨架，其余界面改动都挂在它生成的结构上
    _step('apply_top_width', apply_top_width)    # 顶部右栏加宽：修上游 1/4 宽导致的叠字
    _step('apply_fast_start', apply_fast_start)  # 底座：即便强起关闭，也只插入空壳方法供下游作锚点
    _step('apply_java', apply_java)
    _step('apply_single_layout', apply_single_layout)
    _step('apply_app_name', apply_app_name)
    _step('apply_app_icon', apply_app_icon)
    # apply_top_fix() 已撤：尺寸节流不在保留清单内，全部回上游
    _step('apply_top_transparent', apply_top_transparent)
    _step('apply_static_ui', apply_static_ui)
    _step('apply_slot_align', apply_slot_align)
    _step('apply_btn_whitelist', apply_btn_whitelist)
    _step('apply_speed_fix', apply_speed_fix)
    _step('apply_danmu_alpha', apply_danmu_alpha)
    _step('apply_danmu_doubletap', apply_danmu_doubletap)
    _step('apply_scrim_bg', apply_scrim_bg)
    _step('apply_top_bar_visibility', apply_top_bar_visibility)
    _step('apply_screen_default', apply_screen_default)
    _step('apply_danmu_default', apply_danmu_default)
    _step('apply_ad_switch_final', apply_ad_switch_final)
    _step('apply_render_fix', apply_render_fix)
    _step('apply_aspect_refresh', apply_aspect_refresh)
    _step('apply_download', apply_download)
    _step('apply_download_dir', apply_download_dir)
    _step('apply_download_engine', apply_download_engine)  # 13b：ADM 式分段下载内核
    _step('apply_ext_player', apply_ext_player)  # 13c：mpv + 其他应用
    _step('apply_search_boost', apply_search_boost)
    _step('apply_spacing', apply_spacing)
    _step('apply_download_anywhere', apply_download_anywhere)
    _step('apply_detail_btn_row', apply_detail_btn_row)   # 详情页按钮行等分，修下载粉底被裁
    _step('apply_version_code', apply_version_code)       # versionCode 日期化
    _step('apply_network_ua', apply_network_ua)          # 连接重试 + BOM 剥离；UA 身份由 25a/25b 独立开关控制
    _step('apply_timeout_tune', apply_timeout_tune)      # 超时均衡：解析/起播/HTTP 分层超时
    _step('apply_crash_guard', apply_crash_guard)         # 闪退留痕
    _step('apply_about_version', apply_about_version)     # 关于页显示版本 + 崩溃记录
    _step('apply_update', apply_update)   # 关于页「检查更新」在线升级
    _step('apply_split_keepalive', apply_split_keepalive)  # 分屏不重建 + 失焦继续播
    _step('apply_portrait_bar', apply_portrait_bar)        # 竖屏 9 格 + 片头尾汉字修复
    _step('apply_more_dialog', apply_more_dialog)            # 竖屏更多弹窗（重播/默认/硬解/重置/音轨/视轨）
    _step('apply_full_preview_fix', apply_full_preview_fix)
    _step('apply_sort_fallback', apply_sort_fallback)
    _step('apply_search_source_fix', apply_search_source_fix)
    _step('apply_parse_hardening', apply_parse_hardening)
    _step('apply_fast_start_play', apply_fast_start_play)  # U102：起播提速
    _step('apply_buffer_deep', apply_buffer_deep)          # U111：Exo 深缓冲（抗速度波动）
    _step('apply_tune_play', apply_tune_play)  # 30：IJK 线程 + 地址来源提示
    _step('apply_ad_default_off', apply_ad_default_off)
    _step('apply_runtime_hardening', apply_runtime_hardening)  # U120：失败原因提示 + 控制栏延迟任务清理
    _step('apply_media3_upgrade', apply_media3_upgrade)  # U122：内核 Exo 2.19.1 → Media3 1.8.0
    _step('apply_parse_cache', apply_parse_cache)  # U125：解析结果 5 分钟缓存
    _step('apply_proguard_cleanup', apply_proguard_cleanup)  # U126：清 exoplayer2 死规则
    _step('apply_mpv_kernel', apply_mpv_kernel)  # U127：MPV 内核（第三内核，可选）
    _step('ui_unify', apply_ui_unify)
    _step('live_mpv', apply_live_mpv)
    _step('bar_stable', apply_bar_stable)
    _step('ijk_guard', apply_ijk_guard)
    _step('portrait_fix', apply_portrait_fix)
    _step('detail_button', apply_detail_button)
    _step('mpv_smooth', apply_mpv_smooth)
    _step('switch_keep_pos', apply_switch_keep_pos)
    _step('mpv_stable', apply_mpv_stable)
    _step('merge_kernel', apply_merge_kernel)
    _step('auto_kernel', apply_auto_kernel)
    _step('mpv_subtitle_bridge', apply_mpv_subtitle_bridge)
    _step('mpv_track_bridge', apply_mpv_track_bridge)
    _step('mpv_scale_owner', apply_mpv_scale_owner)
    _step('play_view_center', apply_video_center)
    _step('self_check', self_check)
    _step('audit_cross_ref', audit_cross_ref)
    print('-' * 46)
    print('步骤明细（改=修改已有文件，增/删=文件数）：')
    for name, mo, ne, de, dt in STEP_STATS:
        print('  %-26s 改%-3d 增%-3d 删%-3d %6.2fs' % (name, mo, ne, de, dt))
    zero = [n for n, mo, ne, de, dt in STEP_STATS if mo + ne + de == 0]
    if zero:
        print('  注意：以下步骤 0 改动，若它本应生效，说明锚点漂移了 —— ' + '、'.join(zero))
    print('总耗时 %.1fs' % (time.time() - t_all))
    if REPLACE_MISS or REPLACE_SUSPECT:
        print('  · 锚点替换审计：普通未命中 %d 处、结构锚点未命中 %d 处' %
              (len(REPLACE_MISS), len(REPLACE_SUSPECT)))
        for x in REPLACE_SUSPECT[:12]:
            print('      ! 结构锚点没找到：' + x)
        for x in REPLACE_MISS[:12]:
            print('      · 普通锚点未命中：' + x)
        if REPLACE_SUSPECT:
            print('      ↑ 这些说明对应补丁这一次没生效（增量重跑时属正常，全新树出现即为异常）')
    print('=' * 46)
    print('=== 完成 ===')


if __name__ == '__main__':
    main()
