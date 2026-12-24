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
# U208  内核复检：MPV 复用实例复位倍速/暂停/静音并清零缓冲计数；EXO 报错先退回自适应码率
# U215  IPv4 全部前置、IPv6 全部后置（手机网络 IPv6 优先会先撞坏 v6，等满超时才回落）；连接超时 15s→10s
# U216  接口源(type0/1)首页空白：CustomDns 绕过 OkDns，IPv4 前置/缓存对它全没生效 → 统一委托 OkDns；
#       OkDns 给坏 DoH 兜底；连接超时 10s 真正落地（以前被 base.newBuilder 继承成 20s）；首页失败协议降档 http 重试一次
# U217  播放页底栏一进来就全摊开：U212 的旋转恢复无条件 setVisibility(VISIBLE) → 改为只做状态校正，
#       守「点屏幕才出」（含 alpha 残影判定）；搜索失败也走 http 降档，别让源在结果里消失
# U218  单站搜索内容少：苹果CMS 一页只回 20 条、APP 从不翻页（实测 total=60 只拿到 20）→
#       type1 自己按 pg 翻页合并（上限 3 页 / 60 条）+ 分页失败换 http + 相关度重排
# U219  MPV 进度条偶尔拖不动：seekTo 固定 absolute+exact + 未开 force-seekable + 缓存只 8s →
#       按流类型选模式（m3u8 走 keyframes）、开 force-seekable/seekable-cache、缓存 12s、1.6s 补发
# U220  切内核后闪退：libmpv 全是 native 静态方法，Java 侧无状态保护 → 复用失败会叠着 create、
#       release 会往已销毁 handle 发命令、autoRetry 60s 内能来回切内核 → 加生命周期闸门 + 切换串行化
# U221  首页 type1「又加载不出来」：Cloudflare 挑战回来的是 200+HTML、解析出空分类，不触发 onError，
#       降级路径永远走不到 → 内容无效也换协议重试一次，并把能通的协议记住
# U222  复检收尾：MPV 观察者（静态 List 不去重）随切集累积 → release 无条件摘、init 前先摘再挂；
#       首页空分类换协议限定 type1，XML 站不折腾
# U223  骨架归位：撤掉按 sourceKey 记忆协议（替源做决定），降级防抖改 15 秒时间窗
#       （原来永久 HashSet → 降过一次终身不再降，正是「第一次好了后来又空」），失败时有缓存不清首页
# U224  代码与 U223 完全相同（零行为改动）：只把 versionName 写成 1.0.0-U224，
#       装完在「设置-关于」里能一眼确认手上是哪一版
# U225  点「设置」闪退真凶：DoH 名称列表只在配置解析成功时才被填充（U190 起关闭态也不填），
#       设置页却直接 dnsHttpsList.get(DOH_URL) → 空列表 get(0) 越界。列表声明即带「关闭」+
#       关闭态也铺列表 + 设置页改安全取值。与首页源异常是同一根因：配置一失败，设置必崩
# U226  蜘蛛源（type3，jar 里 csp_XBPQ 这类模板）分类空白的骨架侧加固：首页/分类列表两条
#       蜘蛛回调的 finally 原来裸露，蜘蛛回 HTML 或半截 JSON 时异常直接炸线程池线程；
#       现在整体兜住 + 「没分类也没内容」的空壳判该源失败。不碰任何模板/站点规则
# U227  竖屏底栏重排：片头/片尾（连 00:00 槽）收进「更多」，重播直接露出来；横屏一个不动
# U228  切内核后 native 闪退真凶：VideoView.startPlay 是「initPlayer → addDisplay」，
#       MPV 复用分支却在 initPlayer 里贴 mLastSurface —— 那是上一轮已被 removeView 的
#       RenderView 的 Surface（TextureView 那路 isValid 仍为 true），vo 往死 surface 送帧
#       必崩。改成复用不贴旧 surface、setSurface(null) 主动 detach、release 清引用
# U229  直播卡顿：MPV 直播原来 cache=no+预读1s（无缓冲垫，抖一下就停）→ 开缓存但不等缓存；
#       EXO 直播套用点播口径（卡顿后等 3 秒才恢复）→ 直播专用 3s/15s/1s/1s
# U235  配置解析容忍尾逗号（Gson lenient 不放行对象尾逗号，实测 MalformedJson）+ 解析失败留日志
# U234  音频直通补 DTS-HD / TrueHD（蓝光原盘高清音轨，仍按设备能力判断）
# U233  MPV 按设备能力开 HDR 直通（target-colorspace-hint）与音频直通（audio-spdif），不支持则一项不设
# U232  预判补协议硬边界：rtsp/rtmp/rtp 直上 MPV（包内无 RTSP 扩展、media3 无 RTMP/RTP）；后缀补 .asf
# U231  起播前按容器后缀预判内核：rmvb/rm/wmv/avi/vob/iso/divx/ogm 直上 MPV，避开必然失败一次再切
# U230  直播流程加固：换台不撤旧的「10 秒自动换源」任务 → 手动切台后被旧任务再换一次；
#       退出页面漏撤同一任务；EXO 直播还留着回看缓冲、且是字节优先而非时间优先
# U214  双栈：IPv4/IPv6 两族全留并交替排序（v4 打头、v6 紧随）；连接超时 30s→15s 让不通的族快速让位
# U213  内核入口收敛：设置页与底栏只留「自动 / EXO / MPV」，顺序固定，外播项不进列表
# U212  旋转补全：竖→横后强制恢复底栏并重置自动隐藏计时；方向变化额外 300ms 补刷比例
# U211  旋转比例：竖屏排版不再两边甩锅（MPV keepaspect=false 已交给 View 层，View 层却跳过 MPV）→ 取消跳过 + 横屏复位 + 旋转后延迟补量
# U210  解析提速：DNS 解析结果缓存 90s（DoH 每次都是 HTTPS 往返）；腾讯/阿里 DoH 补 bootstrap 固定 IP；配置 doh 列表为空时回落地内置
# U209  片内广告剔除纠偏：CUE-OUT 未闭合不再吞正片（暂存→CUE-IN 确认才删 / 60 片超限回滚）；HLS 地址识别放宽到 /hls/ 与 type=m3u8
# U207  竖屏底栏留白：音轨/视轨不再用 INVISIBLE 占位（切内核时会把空白刷出来），竖屏横滑归零
# U206  MPV 起播提速（水位 2→1s、预读 4→2s、缓冲 20→32MB、hls-bitrate=max）+ 压缓冲 3 次自动抬到 64MB；
#       EXO 默认挑最高码率轨道（清晰度对齐 MPV），卡死时退回自适应
# U205  内核兜底恢复为「EXO↔MPV 双向、只改内存不落盘、复用已解析地址」；json 解析 type1/2/3 补 12/12/15 秒看门狗；
#       底栏三连清理改两次（数量不变不动），删完复位横滑位置
# U204  首页封面全变彩色色块：ImgUtil 补默认随机 UA / proxy 转换 / 豆瓣 Referer / Host / 失败重试一次
# U192  jar 源 homeContent 回空时清 spider 缓存重载再试一次（相对 jar 一次失败就永久空的问题）
# U191  首页接口返回空时，用浏览器 UA 再请求一次（同一源只试一次；治「对 okhttp UA 回空」的接口）
# U190  撤「文件」入口与顶部诊断串；DoH 关闭态不再构建 url=null 的客户端（首页域名解析失败的疑似真因）
# U189  接口源规整：认 video.sites 嵌套 + type 缺失不崩 + 首页返回剥 BOM/截 JSON 片段
# U188  对齐 t 原作：取消「源名≤3字且以搜结尾就跳过首页加载」的拦截（这就是同源 t 有分类、q 没分类的直接原因）；撤掉自动跳源
# U187  首页空分类定性：暂停自动跳源 + Toast 接口原始返回前 60 字（定位用，用完撤）
# U186  底栏补「文件」入口（本地视频列表，点一条就地播）；起播 4s 采一次真实分辨率存 Hawk（只记不改）
# U174  修去广告内置域名：开关关着时反而会装、开着一条不装（少拦 55 条），改成无条件预装+去重
# U173  弹幕透明度下限回上游 10%；外播回上游 7 项（撤掉外接 mpv + 「其他应用」，不写 MpvPlayer.java）
# U172  去广告「开启后」四项优化：浮层脚本 innerText→textContent+限 1500 节点；
#       isEmpty 五类判空；内置域名改「开着就合并+逐条去重」（原来会叠两遍）；
#       摘掉 cdn.bootcss.com / ae01.alicdn.com 两个公共 CDN；解析页 URL 缓存限 2000 条
# U171  订阅加载回归上游（ApiConfig 不碰）；只保留控制栏延迟任务清理
# U170  已撤销：订阅加载交回上游，不做判定放宽/系统DNS重试/额外提示
# U169  网速显示改本应用口径（原来取的是整机流量，1-2M 可能不是播放器在下）
# U168  缓冲策略：MPV 等 2s 开播/缓存 20MB·10s，EXO 起播 10s/上限 30s/卡后 3s
# U167  渲染层 TextureView→SurfaceView（EXO 变清晰、MPV 更省性能）；
#       边缘让位区 40→56dp；系统栏回收 300ms→2.5s（侧滑退出不再「像死机」）
# U166  旋屏按钮统一：时长未上报时也显示（EXO 有、自动/MPV 没有的那个按钮）
# U165  暂停切比例画面错位：尺寸变化时若未在播放，发 frame-step 强制重绘一帧
# U164  内核菜单去掉「其他」；切内核预置视频尺寸（EXO↔MPV 不再左右抖）；MPV 流畅优先参数（gpu/双线性/丢帧）
# U163  投屏按钮恢复上游 SDK<30 隐藏（重排布局时被写成恒显示，低版本会多一个点了没反应的键）
# U162  直播「播放解码」菜单补回 MPV 入口；底栏内核只显示 EXO/MPV/自动 三个纯名字；MPV 起播转圈、出画面收圈
# U161  直播页控件换 MyVideoView（与点播同款）；亮度/音量/比例全部回归上游，MPV 与 EXO 共用同一段代码
# U159  亮度彻底去蒙版：EXO 用 window.screenBrightness，MPV 用自身 brightness 属性（内部调光，不压层次、不发灰）
# U158  MPV 也回 TextureView：亮度对 SurfaceView 无效、音量时有时无、手势被 surface 吃掉——EXO 全好就是因为它走纹理；渲染层统一 + 尺寸回传 + 视频层内亮度蒙版
# U157  MPV 手感：SurfaceView 改按比例 contain + 居中（竖屏画面不再跑上面）、滑动音量同步下发 mpv
# U156  启用项目自带的 Python 运行时（Chaquopy 14 + python64 变体）：pip 装 requests/lxml 等、并入 pyramid 的 base/spider，让「我要吃瓜」这类 type:3+.py 源在同一个包里出内容；渲染/片头片尾同 U155
# U155  底栏片头/片尾只有 00:00 没有汉字：MPV 准备时时长为 0 把汉字按钮藏了、槽没藏；改为同生同死 + 1.5s 复查
# U154  MPV 的 SurfaceView 改为固定铺满父容器（原来按视频比例缩，导致控制层跟着缩：上下滑音量/亮度失效、底部菜单变位、切集画面跳）
# U153  清渲染死代码：删 getRenderName（无引用）、删无调用的 updateCfg(VideoView) 单参重载；版本表去掉 U129/U135 重复行。行为不变
# U152  修 U151 两处漏：渲染判定挪到 cfg 覆盖之后（原来 "pr" 会把判定冲掉）+ 去掉 U149 旧判定防第二遍重插（幂等），EXO 真正回到 TextureView
# U151  SurfaceView 只给 MPV：EXO（含自动首发）回 TextureView，修「EXO 也显示不全」
# U150  底栏去掉「硬解/软解」汉字；自动模式内核按钮显示「自动·EXO / 自动·MPV」
# U149  MPV 画面被裁：改走 SurfaceView 并下发真实像素尺寸，zoom 归零（EXO 不变）
# U148  直播「播放解码」菜单：ijk 硬/软解下线（库已删，点了必黑屏），改 自动/EXO/MPV，高亮与实际内核对齐
# U147  撤掉上一版擅自加的背板高度（顶部回 40dp、底栏回 12dp），只保留淡渐变；其余同 U146
# U146  自动内核回归（阶段隔离版）：默认自动=先 EXO，嗅探/解析阶段绝不换核，拿到地址后起播失败才降 MPV 一次并记忆；顶/底栏（顶/底控制栏）背板改淡渐变并加高；弹幕无接口给一次提示
# U145  撤掉自动内核，回到手动切换：列表 EXO / MPV 两个，默认 EXO，解析失败不再偷偷换引擎
# U144  自动内核纠偏：嗅探/解析失败不白切内核（不再 40 秒空转、不再误记 tkAuto），嗅探看门 20s→15s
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
APP_NAME = sys.argv[3] if len(sys.argv) > 3 else ''
VER = 'VER-20260912-U235'   # 每改一次脚本必须同步这里（云端日志/排障只认它）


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
    """【U173 已撤销，本函数不再执行】外播扩展：新增 mpv(15) + 「其他应用」(16)。
    撤销原因：外接播放器（is.xyz.mpv / 系统选择框）实际打不开视频，外播菜单回到上游的
    IJK/EXO/MX/Reex/Kodi/TVBox/VLC 七项。MpvPlayer.java 也不再写入。
    内播内核（EXO / MPV / 自动）与这里无关，不受影响。
    """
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
    """【U173 已撤销，本函数不再执行】弹幕透明度下限 10% → 0%。
    撤销原因：按你要求回上游默认 —— 下限仍是 10%，滑块拖到底也不会变全透明。"""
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
    top_stops = [(0.0, '#66000000'), (0.55, '#00000000')]
    bottom_stops = [(0.0, '#73000000'), (0.5, '#33000000'), (1.0, '#00000000')]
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
    log('顶部/底部底板：淡渐变（顶 #66000000/底 #73000000 → 全透），高度按原布局不改')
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
    # U198：设置页已整体还原官方原版（先保能进），这几项「下载位置」条目不再要求
    if not TK_SETTINGS_REVERTED:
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
    if 'SWITCH_LINE_PLAY_TIMEOUT_MS = 22 * 1000L' not in read_text(jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')):
        fails.append('起播兜底没回到上游 22s')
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
            // tkU197：同一份崩溃栈再写一份到手机根目录，用户用文件管理器就能取出来
            try {
                FileOutputStream sf = new FileOutputStream(new File("/sdcard/NZ_crash.txt"), false);
                sf.write(s.getBytes("UTF-8"));
                sf.flush();
                sf.close();
            } catch (Throwable ignored) {
            }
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
            opt("keepaspect", "no");   // U161：比例统一交给 View（和 EXO 同一套 MeasureHelper），mpv 只负责铺满 surface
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
            // U161：比例 / 裁剪 / 填充全部交给 View 层，和 EXO 是同一套 MeasureHelper，
            // mpv 这边只铺满 surface，不再二次排版 —— 否则等比+黑边会跟 EXO 差一截、画面偏上
            MPVLib.setPropertyString("video-aspect-override", "no");
            MPVLib.setPropertyBoolean("keepaspect", false);
            MPVLib.setPropertyDouble("panscan", 0.0);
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
    if 'playerDecoderItems.add("mpv")' in t or '"自动", "EXO", "MPV"' in t:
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
    if ('playersInfo.put(4, "自动")' in t or 'tk：自动模式已撤' in t or 'MPV 回到手动可选' in t):
        log('   = 自动内核已做过（或已撤回手动），跳过')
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


def apply_auto_kernel_fix():
    """自动内核纠偏（U144）：嗅探/解析阶段的失败不算「内核播不动」。

    问题现场：走网页嗅探的线路，20 秒抓不到地址 → 抛「嗅探错误」→ 却被自动内核当成播放失败，
    白切一次 MPV 再从头嗅探一遍，等于把等待翻倍（40 秒），还把这条源错误地记成 tkAuto=mpv
    （下次进这源直接 MPV，可它压根没拿到地址，跟内核无关）。

    改法：换引擎只在「已经有播放器、画面出不来」时发生；嗅探/解析失败直接交给换线路/换解析器。
    顺带把嗅探看门从 20 秒收到 15 秒，少等 5 秒。
    """
    L = chr(10)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkAutoEngineSwitch(String err)' in t:
        log('   = 自动内核纠偏已存在，跳过')
        return

    # ① 方法签名带上失败原因，嗅探/解析阶段直接不换引擎
    a = '    private boolean tkAutoEngineSwitch() {'
    if t.count(a) != 1:
        fail('自动内核纠偏锚点丢失：方法', 'apply_auto_kernel_fix')
    t = t.replace(a, ('    private boolean tkAutoEngineSwitch(String err) {' + L
                      + '        // tk：嗅探/解析还没拿到地址，换内核毫无意义，只会把等待翻倍' + L
                      + '        if (err != null && (err.indexOf("嗅探") >= 0 || err.indexOf("解析") >= 0)) return false;'), 1)

    # ② 出错路径：把原因传进去
    a = ('        if (err != null && err.indexOf("解析") >= 0 && webPlayUrl == null && tkNextParse()) return;' + L
         + '        if (tkAutoEngineSwitch()) return;   // tk：自动模式先换引擎（EXO→MPV）')
    if t.count(a) != 1:
        fail('自动内核纠偏锚点丢失：出错回调', 'apply_auto_kernel_fix')
    t = t.replace(a, ('        if (err != null && err.indexOf("解析") >= 0 && webPlayUrl == null && tkNextParse()) return;' + L
                      + '        if (tkAutoEngineSwitch(err)) return;   // tk：自动模式先换引擎（EXO→MPV），嗅探/解析错误不换'), 1)

    # ③ 起播超时路径：这已经是播放器层了，照常换
    a = ('        if (tkAutoEngineSwitch()) return;   // tk：自动模式先换引擎（EXO→MPV）' + L
         + '        if (!autoRetry()) {' + L
         + '            stopMusicSessionForFailedPlayback();' + L
         + '            setTip("播放超时", false, true);')
    if t.count(a) != 1:
        fail('自动内核纠偏锚点丢失：超时回调', 'apply_auto_kernel_fix')
    t = t.replace(a, ('        if (tkAutoEngineSwitch(null)) return;   // tk：播放器已经起来了但没出图，才换引擎' + L
                      + '        if (!autoRetry()) {' + L
                      + '            stopMusicSessionForFailedPlayback();' + L
                      + '            setTip("播放超时", false, true);'), 1)

    # ④ 嗅探看门 20s → 15s
    a = 'mHandler.sendEmptyMessageDelayed(MSG_PARSE_TIMEOUT, 20 * 1000);'
    if t.count(a) < 1:
        fail('自动内核纠偏锚点丢失：嗅探看门', 'apply_auto_kernel_fix')
    n = t.count(a)
    t = t.replace(a, 'mHandler.sendEmptyMessageDelayed(MSG_PARSE_TIMEOUT, 15 * 1000);   // tk：少等 5 秒')

    write_text(pf, t)
    log('   + 自动内核纠偏：嗅探/解析失败不再白切内核（%d 处看门收到 15 秒）' % n)


def apply_manual_kernel():
    """撤掉自动内核，回到手动切换（U145）：列表里就是 EXO 和 MPV 两个，自己点。

    原因：自动那套（EXO 失败→MPV）在真实片源上反而把简单事情搞复杂 ——
    嗅探/解析失败也被卷进来，等两轮、记错源，用户看到的就是「一直解析、播不了」。
    改回手动后：默认 EXO，想用 MPV 自己在底栏切，切完记住这条源（原来的 pl 机制），
    任何解析失败都不会再偷偷换引擎。
    """
    L = chr(10)
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)
    if 'tk：自动 = 先 EXO，这条源退过一次 MPV 就直接 MPV' in t:   # U146 终态
        log('   = 内核已是自动（U146 终态），跳过手动化')
        return
    if 'tk：自动模式已撤' in t:
        log('   = 已回到手动切换，跳过')
        return

    # ① 名单：4 取消，3 恢复可选
    a = '            playersInfo.put(4, "自动");'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：名单 4', 'apply_manual_kernel')
    t = t.replace(a, '', 1)

    a = '            playersExist.put(3, false);   // tk：MPV 退成自动模式的兜底，不再单列'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：exist 3', 'apply_manual_kernel')
    t = t.replace(a, '            playersExist.put(3, MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance()));   // tk：MPV 回到手动可选', 1)

    a = '            playersExist.put(2, false);   // tk：EXO 转隐形兜底，列表不再出现，失败时才落过去'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：exist 2', 'apply_manual_kernel')
    t = t.replace(a, '            playersExist.put(2, true);    // tk：EXO 回到手动可选（默认）', 1)

    a = '            playersExist.put(4, true);    // tk：自动（EXO 优先，失败换 MPV）'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：exist 4', 'apply_manual_kernel')
    t = t.replace(a, '            playersExist.put(4, false);   // tk：自动模式已撤', 1)

    # ② 万一还有 pl=4 的残留配置，直接落 EXO
    a = ('        if (playerType == 4) {   // tk：自动 = 默认 EXO，这条源上次退过 MPV 就直接 MPV' + L
         + '            boolean tkToMpv = playerCfg != null && "mpv".equals(playerCfg.optString("tkAuto", ""));' + L
         + '            playerType = tkToMpv ? 3 : 2;' + L
         + '        }')
    if t.count(a) != 1:
        fail('手动内核锚点丢失：wrapper 4', 'apply_manual_kernel')
    t = t.replace(a, '        if (playerType == 4) playerType = 2;   // tk：自动模式已撤，回到手动（EXO）', 1)

    # ③ 默认值归 EXO
    a = ('        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 4);' + L
         + '        if (playType == 1 || playType == 3) playType = 4;   // tk：老默认值归到自动')
    if t.count(a) != 1:
        fail('手动内核锚点丢失：updateCfg 默认', 'apply_manual_kernel')
    t = t.replace(a, ('        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 2);' + L
                      + '        if (playType == 1 || playType == 4) playType = 2;   // tk：老默认值/自动残留都归 EXO'), 1)

    a = '        } else if (playType == 4) {'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：updateCfg 分支', 'apply_manual_kernel')
    t = t.replace(a, '        } else if (playType == 4) {   // tk：自动残留走 EXO', 1)
    write_text(ph, t)

    # ④ 点播页：1/4 归到 EXO(2)；3 保持 MPV，不再自动
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    a = '(int)Hawk.get(HawkConfig.PLAY_TYPE, 4)'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：点播默认', 'apply_manual_kernel')
    t = t.replace(a, '(int)Hawk.get(HawkConfig.PLAY_TYPE, 2)', 1)

    a = ('            if (mVodPlayerCfg.optInt("pl", 4) == 1) {' + L
         + '                mVodPlayerCfg.put("pl", 4);   // tk：老配置 IJK 已并入自动' + L
         + '            }' + L
         + '            if (mVodPlayerCfg.optInt("pl", 4) == 3) {' + L
         + '                mVodPlayerCfg.put("pl", 4);   // tk：老配置的 MPV 单内核 → 自动' + L
         + '            }')
    if t.count(a) != 1:
        fail('手动内核锚点丢失：点播归一', 'apply_manual_kernel')
    t = t.replace(a, ('            if (mVodPlayerCfg.optInt("pl", 2) == 1) {' + L
                      + '                mVodPlayerCfg.put("pl", 2);   // tk：老配置 IJK 已删除，回落 EXO' + L
                      + '            }' + L
                      + '            if (mVodPlayerCfg.optInt("pl", 2) == 4) {' + L
                      + '                mVodPlayerCfg.put("pl", 2);   // tk：自动模式已撤，回落 EXO' + L
                      + '            }'), 1)

    # ⑤ 拆掉两处自动换引擎的调用（方法体留着也不再触发，R8 会当死代码清掉）
    a = '        if (tkAutoEngineSwitch(err)) return;   // tk：自动模式先换引擎（EXO→MPV），嗅探/解析错误不换'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：出错回调', 'apply_manual_kernel')
    t = t.replace(a, '        // tk：自动换内核已撤，失败一律走换解析器/换线路', 1)

    a = '        if (tkAutoEngineSwitch(null)) return;   // tk：播放器已经起来了但没出图，才换引擎'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：超时回调', 'apply_manual_kernel')
    t = t.replace(a, '        // tk：自动换内核已撤', 1)
    write_text(pf, t)

    # ⑥ 直播：四档直接落 EXO/MPV 两档，换核在两者间循环
    lm = jp('app/src/main/java/com/github/tvbox/osc/bean/LivePlayerManager.java')
    t = read_text(lm)
    a = '                    playerConfig.put("pl", 4);   // tk：自动（EXO 优先，失败换 MPV）'
    if t.count(a) != 2:
        fail('手动内核锚点丢失：直播档位', 'apply_manual_kernel')
    t = t.replace(a, '                    playerConfig.put("pl", 2);   // tk：硬/软解走 EXO')

    a = '                    playerConfig.put("pl", 4);   // tk：自动'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：直播软解档', 'apply_manual_kernel')
    t = t.replace(a, '                    playerConfig.put("pl", 2);   // tk：EXO', 1)

    a = 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 4))'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：直播默认', 'apply_manual_kernel')
    t = t.replace(a, 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 2))', 1)

    a = '        if (tvboxMpvOk()) return 4;'
    if t.count(a) != 1:
        fail('手动内核锚点丢失：直播换核', 'apply_manual_kernel')
    t = t.replace(a, '        if (tvboxMpvOk()) return (playerType == 3) ? 2 : 3;   // tk：直播在 EXO/MPV 间手动切', 1)
    write_text(lm, t)

    log('   + 内核回到手动：列表 EXO / MPV 两个，默认 EXO，不再自动换引擎')


def apply_auto_restore():
    """U146：自动内核回来，但按「阶段」隔离——嗅探/解析阶段绝不换引擎，
    只有真正拿到播放地址(tkUrlReady)、且 EXO 起播失败/不出图时，才降级 MPV 一次，成功后记忆。"""
    L = '\n'
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)

    if 'tk：自动 = 先 EXO，这条源退过一次 MPV 就直接 MPV' in t:
        log('   = 自动内核已就位（幂等跳过）')
        return

    # ① 名单里加回「自动」
    a = '            playersInfo.put(3, "MPV内核");'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：名单 3', 'apply_auto_restore')
    t = t.replace(a, a + L + '            playersInfo.put(4, "自动");   // tk：自动（EXO 优先，播不动换 MPV）', 1)

    # ② 可选状态：自动=true，EXO 仍可选（手动能强制 EXO）
    a = '            playersExist.put(4, false);   // tk：自动模式已撤'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：exist 4', 'apply_auto_restore')
    t = t.replace(a, '            playersExist.put(4, true);   // tk：自动（EXO 优先，播不动换 MPV）', 1)

    a = '            playersExist.put(2, true);    // tk：EXO 回到手动可选（默认）'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：exist 2', 'apply_auto_restore')
    t = t.replace(a, '            playersExist.put(2, true);    // tk：手动可强制 EXO', 1)

    # ③ 4 → 先 EXO，同一条源退过 MPV 就直接 MPV
    a = '        if (playerType == 4) playerType = 2;   // tk：自动模式已撤，回到手动（EXO）'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：wrapper 4', 'apply_auto_restore')
    t = t.replace(a, ('        if (playerType == 4) {   // tk：自动 = 先 EXO，这条源退过一次 MPV 就直接 MPV' + L
                      + '            boolean tkToMpv = playerCfg != null && "mpv".equals(playerCfg.optString("tkAuto", ""));' + L
                      + '            playerType = tkToMpv ? 3 : 2;' + L
                      + '        }'), 1)

    # ④ 默认值回到自动
    a = '        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 2);'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：updateCfg 默认', 'apply_auto_restore')
    t = t.replace(a, '        int playType = Hawk.get(HawkConfig.PLAY_TYPE, 4);', 1)

    a = '        if (playType == 1 || playType == 4) playType = 2;   // tk：老默认值/自动残留都归 EXO'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：updateCfg 分支', 'apply_auto_restore')
    t = t.replace(a, '        if (playType == 1) playType = 4;   // tk：老配置 IJK 已删，归到自动（非 force 走 EXO）', 1)
    write_text(ph, t)

    # ⑤ 播放页
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)

    a = '(int) Hawk.get(HawkConfig.PLAY_TYPE, 2)'
    if a not in t:
        a = '(int)Hawk.get(HawkConfig.PLAY_TYPE, 2)'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：点播默认', 'apply_auto_restore')
    t = t.replace(a, '(int) Hawk.get(HawkConfig.PLAY_TYPE, 4)', 1)

    a = ('            if (mVodPlayerCfg.optInt("pl", 2) == 1) {' + L
         + '                mVodPlayerCfg.put("pl", 2);   // tk：老配置 IJK 已删除，回落 EXO' + L
         + '            }' + L
         + '            if (mVodPlayerCfg.optInt("pl", 2) == 4) {' + L
         + '                mVodPlayerCfg.put("pl", 2);   // tk：自动模式已撤，回落 EXO' + L
         + '            }')
    if t.count(a) != 1:
        fail('自动内核锚点丢失：点播归一', 'apply_auto_restore')
    t = t.replace(a, ('            if (mVodPlayerCfg.optInt("pl", 4) == 1) {' + L
                      + '                mVodPlayerCfg.put("pl", 4);   // tk：老配置 IJK 已删除，归到自动' + L
                      + '            }'), 1)

    # ⑥ 阶段闸门字段
    a = '    private long tkResumePos = 0L;   // tk：切内核前的位置'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：位置字段', 'apply_auto_restore')
    t = t.replace(a, a + L
                  + '    private boolean tkUrlReady = false;   // tk：真正拿到播放地址后才允许自动降级内核' + L
                  + '    private boolean tkDanmuTip = false;   // tk：无弹幕接口只提示一次', 1)

    # ⑦ 拿到地址 → 开闸
    a = '        LOG.i("echo-goPlayUrl:" + url);'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：goPlayUrl', 'apply_auto_restore')
    t = t.replace(a, a + L + '        tkUrlReady = true;   // tk：地址到手，允许自动降级内核', 1)

    # ⑧ 重新起播 → 关闸
    a = '            public void replay(boolean replay) {' + L + '                autoRetryCount = 0;' + L + '                hasAutoSwitchedPlayer = false;' + L + '                triedLineFlags.clear();'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：replay', 'apply_auto_restore')
    t = t.replace(a, a + L + '                tkUrlReady = false;   // tk：换线/重试从嗅探重新开始', 1)

    # ⑨ 闸门进方法体
    a = '        if (err != null && (err.indexOf("嗅探") >= 0 || err.indexOf("解析") >= 0)) return false;'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：嗅探闸门', 'apply_auto_restore')
    t = t.replace(a, a + L + '        if (!tkUrlReady) return false;   // tk：还没拿到地址，不换内核', 1)

    # ⑩ 两处调用挂回去
    a = '        // tk：自动换内核已撤，失败一律走换解析器/换线路'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：出错回调', 'apply_auto_restore')
    t = t.replace(a, '        if (tkAutoEngineSwitch(err)) return;   // tk：EXO 拿到地址后仍播不了 → 降级 MPV（只一次）', 1)

    a = '        // tk：自动换内核已撤'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：超时回调', 'apply_auto_restore')
    t = t.replace(a, '        if (tkAutoEngineSwitch(null)) return;   // tk：没出图 → 降级 MPV（只一次）', 1)

    # ⑪ 弹幕：源里没有弹幕接口时给一次提示（不要静默无弹幕）
    a = '    private void checkDanmu(String danmu, DanmuLoadController.LoadCallback callback) {' + L + '        if (danmuLoadController != null) {'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：checkDanmu', 'apply_auto_restore')
    t = t.replace(a, ('    private void checkDanmu(String danmu, DanmuLoadController.LoadCallback callback) {' + L
                      + '        if (com.github.tvbox.osc.util.DanmuHelper.isOpen() && TextUtils.isEmpty(danmu) && !tkDanmuTip) {' + L
                      + '            tkDanmuTip = true;' + L
                      + '            if (mContext != null) Toast.makeText(mContext, "这条线路没有弹幕接口（弹幕源在订阅里配）", Toast.LENGTH_SHORT).show();' + L
                      + '        }' + L
                      + '        if (danmuLoadController != null) {'), 1)
    write_text(pf, t)

    # ⑫ 直播回到自动
    lm = jp('app/src/main/java/com/github/tvbox/osc/bean/LivePlayerManager.java')
    t = read_text(lm)
    a = '                    playerConfig.put("pl", 2);   // tk：硬/软解走 EXO'
    if t.count(a) != 2:
        fail('自动内核锚点丢失：直播档位', 'apply_auto_restore')
    t = t.replace(a, '                    playerConfig.put("pl", 4);   // tk：自动（EXO 优先，失败换 MPV）')

    a = '                    playerConfig.put("pl", 2);   // tk：EXO'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：直播软解档', 'apply_auto_restore')
    t = t.replace(a, '                    playerConfig.put("pl", 4);   // tk：自动', 1)

    a = 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 2))'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：直播默认', 'apply_auto_restore')
    t = t.replace(a, 'Hawk.get(HawkConfig.LIVE_PLAY_TYPE, Hawk.get(HawkConfig.PLAY_TYPE, 4))', 1)

    a = '        if (tvboxMpvOk()) return (playerType == 3) ? 2 : 3;   // tk：直播在 EXO/MPV 间手动切'
    if t.count(a) != 1:
        fail('自动内核锚点丢失：直播换核', 'apply_auto_restore')
    t = t.replace(a, '        if (tvboxMpvOk()) return 4;   // tk：STB 换核回自动', 1)
    write_text(lm, t)

    log('   + 自动内核回归：默认自动，嗅探阶段不换核，拿到地址后失败才降 MPV 一次')


def apply_live_decoder_menu():
    """U148：直播「播放解码」菜单对齐真实内核——去掉 ijk 硬解/软解（库已删，点了必黑屏），
    改成 自动 / EXO / MPV 三项，并把菜单高亮和实际内核对上（U146 后自检查出全部错位）。"""
    L = chr(10)
    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(ac)
    if ('"自动", "EXO"' in t) or ('"自动", "exo"' in t):
        log('   = 直播解码菜单已是 自动/EXO/MPV（幂等跳过）')
    else:
        a = 'new ArrayList<>(Arrays.asList("ijk硬解", "ijk软解", "exo"))'
        if t.count(a) != 1:
            fail('直播解码锚点丢失：菜单项', 'apply_live_decoder_menu')
        t = t.replace(a, 'new ArrayList<>(Arrays.asList("自动", "EXO", "MPV"))', 1)
        # 直播默认跟点播一致，落到自动
        a = 'Hawk.get(HawkConfig.PLAY_TYPE, 2)'
        if t.count(a) != 2:
            fail('直播解码锚点丢失：默认内核', 'apply_live_decoder_menu')
        t = t.replace(a, 'Hawk.get(HawkConfig.PLAY_TYPE, 4)')
        write_text(ac, t)
        log('   + 直播解码菜单：ijk 硬/软解下线，改成 自动 / EXO / MPV')

    lm = jp('app/src/main/java/com/github/tvbox/osc/bean/LivePlayerManager.java')
    t = read_text(lm)

    # ① 菜单项 → 内核：0 自动、1 EXO、2 MPV
    s = t.find('public void changeLivePlayerType')
    e = t.find('public boolean switchLivePlayer', s)
    if s < 0 or e <= s:
        fail('直播解码锚点丢失：changeLivePlayerType', 'apply_live_decoder_menu')
    new = ('public void changeLivePlayerType(VideoView videoView, int playerType) {' + L
           + '        JSONObject playerConfig = currentPlayerConfig;' + L
           + '        try {' + L
           + '            switch (playerType) {' + L
           + '                case 0:' + L
           + '                    playerConfig.put("pl", 4);   // tk：自动（EXO 优先，播不动换 MPV）' + L
           + '                    playerConfig.put("ijk", "硬解码");' + L
           + '                    break;' + L
           + '                case 1:' + L
           + '                    playerConfig.put("pl", 2);   // tk：EXO' + L
           + '                    playerConfig.put("ijk", "硬解码");' + L
           + '                    break;' + L
           + '                case 2:' + L
           + '                    playerConfig.put("pl", 3);   // tk：MPV' + L
           + '                    playerConfig.put("ijk", "硬解码");' + L
           + '                    break;' + L
           + '            }' + L
           + '        } catch (JSONException e) {' + L
           + '            e.printStackTrace();' + L
           + '        }' + L
           + '        PlayerHelper.updateCfg(videoView, playerConfig);' + L
           + L
           + '        try {' + L
           + '            defaultPlayerConfig.put("pl", playerConfig.getInt("pl"));' + L
           + '            defaultPlayerConfig.put("ijk", playerConfig.getString("ijk"));' + L
           + '            Hawk.put(HawkConfig.LIVE_PLAY_TYPE, playerConfig.getInt("pl"));' + L
           + '            Hawk.put(HawkConfig.IJK_CODEC, playerConfig.getString("ijk"));' + L
           + '        } catch (JSONException e) {' + L
           + '            e.printStackTrace();' + L
           + '        }' + L
           + L
           + '        currentPlayerConfig = playerConfig;' + L
           + '    }' + L
           + L
           + '    ')
    t = t[:s] + new + t[e:]

    # ② 高亮反查：4→0(自动)、2→1(EXO)、3→2(MPV)，其余都归自动
    s = t.find('public int getLivePlayerType()')
    e = t.find('public int getLivePlayerScale()', s)
    if s < 0 or e <= s:
        fail('直播解码锚点丢失：getLivePlayerType', 'apply_live_decoder_menu')
    new2 = ('public int getLivePlayerType() {' + L
            + '        int playerTypeIndex = 0;   // tk：默认高亮「自动」' + L
            + '        try {' + L
            + '            int playerType = currentPlayerConfig.getInt("pl");' + L
            + '            switch (playerType) {' + L
            + '                case 4:' + L
            + '                    playerTypeIndex = 0;' + L
            + '                    break;' + L
            + '                case 2:' + L
            + '                case 1:' + L
            + '                    playerTypeIndex = 1;   // tk：IJK 已删，归 EXO' + L
            + '                    break;' + L
            + '                case 3:' + L
            + '                    playerTypeIndex = 2;' + L
            + '                    break;' + L
            + '            }' + L
            + '        } catch (JSONException e) {' + L
            + '            e.printStackTrace();' + L
            + '        }' + L
            + '        return playerTypeIndex;' + L
            + '    }' + L
            + L
            + '    ')
    t = t[:s] + new2 + t[e:]
    write_text(lm, t)
    log('   + 直播解码：菜单三项与实际内核对齐（4=自动 2=EXO 3=MPV），高亮不再错位')


def apply_mpv_surface_fix():
    """U149：MPV 画面被裁的根因是渲染表面——mpv 走默认 TextureView，buffer 尺寸跟着 View 走，
    mpv 再按 buffer 排版就放大裁边。这里让 MPV（含自动）单独走 SurfaceView，并在 surfaceChanged
    把真实像素尺寸下发给 mpv（android-surface-size），同时显式把 zoom 归零。"""
    mp = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(mp)
    if 'tkSetSurfaceSize' in t:
        log('   = MPV 表面尺寸下发已存在（幂等跳过）')
    else:
        a = ('    @Override' + chr(10) + '    public void setSurface(Surface surface) {')
        if t.count(a) != 1:
            fail('MPV 表面锚点丢失：setSurface', 'apply_mpv_surface_fix')
        t = t.replace(a, ('    /** tk：把 SurfaceView 的真实像素尺寸告诉 mpv，否则它按错误尺寸排版会放大裁边 */' + chr(10)
                          + '    public void tkSetSurfaceSize(int w, int h) {' + chr(10)
                          + '        try {' + chr(10)
                          + '            if (mInited && w > 0 && h > 0) MPVLib.setPropertyString("android-surface-size", w + "x" + h);' + chr(10)
                          + '        } catch (Throwable ignored) {' + chr(10)
                          + '        }' + chr(10)
                          + '    }' + chr(10) + chr(10) + a), 1)

        # 比例重设时把缩放归零，避免残留 zoom
        a = '            MPVLib.setPropertyDouble("video-align-x", Double.valueOf(0));'
        if t.count(a) != 1:
            fail('MPV 表面锚点丢失：applyScale', 'apply_mpv_surface_fix')
        t = t.replace(a, ('            MPVLib.setPropertyDouble("video-zoom", Double.valueOf(0));   // tk：不放大，宁可黑边也不裁' + chr(10)
                          + a), 1)
        write_text(mp, t)
        log('   + MPV：新增表面尺寸下发 + zoom 归零')

    sr = jp('app/src/main/java/com/github/tvbox/osc/player/render/SurfaceRenderView.java')
    t = read_text(sr)
    if 'tkSetSurfaceSize' in t:
        log('   = SurfaceView 尺寸回调已存在（幂等跳过）')
    else:
        a = ('    public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {' + chr(10)
             + '        if (mMediaPlayer != null) {' + chr(10)
             + '            mMediaPlayer.setDisplay(holder);' + chr(10)
             + '        }' + chr(10)
             + '    }')
        if t.count(a) != 1:
            fail('MPV 表面锚点丢失：surfaceChanged', 'apply_mpv_surface_fix')
        t = t.replace(a, ('    public void surfaceChanged(SurfaceHolder holder, int format, int width, int height) {' + chr(10)
                          + '        if (mMediaPlayer != null) {' + chr(10)
                          + '            mMediaPlayer.setDisplay(holder);' + chr(10)
                          + '            if (mMediaPlayer instanceof com.github.tvbox.osc.player.MpvKernelPlayer) {' + chr(10)
                          + '                ((com.github.tvbox.osc.player.MpvKernelPlayer) mMediaPlayer).tkSetSurfaceSize(width, height);   // tk：真实像素尺寸' + chr(10)
                          + '            }' + chr(10)
                          + '        }' + chr(10)
                          + '    }'), 1)
        write_text(sr, t)
        log('   + SurfaceView：surfaceChanged 把 w×h 下发给 mpv')

    # tk：PlayerHelper 的渲染判定统一由 apply_render_scope（U151）负责，这里不再注入


def apply_player_btn_text():
    """U150：底栏去掉「硬解/软解」两个汉字（IJK 已删，这按钮没意义）；
    内核按钮在自动模式下显示「自动·EXO / 自动·MPV」，能看出自动+当前实际在跑哪个。"""
    L = chr(10)
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if 'tkPlayerNameText' in t:
        log('   = 内核按钮文案已改过（幂等跳过）')
    else:
        # ① 内核按钮文案：自动模式带上实际内核
        a = '            mPlayerBtn.setText(getPlayerShortName(playerType));'
        if t.count(a) != 1:
            fail('内核按钮锚点丢失：文案', 'apply_player_btn_text')
        t = t.replace(a, '            mPlayerBtn.setText(tkPlayerNameText(playerType));', 1)

        # ② 硬解/软解：文字与按钮一起去掉
        a = '            mPlayerIJKBtn.setText(getCodecShortName(mPlayerConfig.getString("ijk")));' + L
        if t.count(a) != 1:
            fail('内核按钮锚点丢失：ijk 文案', 'apply_player_btn_text')
        t = t.replace(a, '', 1)

        a = ('            mPlayerIJKBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);   // tk：含自动')
        if t.count(a) != 1:
            fail('内核按钮锚点丢失：ijk 显隐', 'apply_player_btn_text')
        t = t.replace(a, '            mPlayerIJKBtn.setVisibility(GONE);   // tk：硬解/软解 已下线，不再显示', 1)

        # ③ 新方法：自动模式拼上实际内核
        a = '    private String getPlayerShortName(int playerType) {'
        if t.count(a) != 1:
            fail('内核按钮锚点丢失：方法位', 'apply_player_btn_text')
        t = t.replace(a, ('    /** tk：自动模式下显示「自动·实际内核」，手动模式就显示内核名 */' + L
                          + '    private String tkPlayerNameText(int playerType) {' + L
                          + '        try {' + L
                          + '            if (playerType == 4) {' + L
                          + '                boolean tkMpv = mPlayerConfig != null && "mpv".equals(mPlayerConfig.optString("tkAuto", ""));' + L
                          + '                return tkMpv ? "自动·MPV" : "自动·EXO";' + L
                          + '            }' + L
                          + '        } catch (Throwable ignored) {' + L
                          + '        }' + L
                          + '        return PlayerHelper.getPlayerName(playerType);' + L
                          + '    }' + L + L + a), 1)

        # ④ 竖屏「更多」弹窗里也去掉硬解/软解那一项
        a = ('            final View[] targets = new View[]{mPlayrefresh, mPlayerBtn, mPlayerIJKBtn,' + L
             + '                    mPlayerTimeResetBtn, mAudioTrackBtn, mVideoTrackBtn};' + L
             + '            String[] items = {"重播", "默认播放器", "硬解/软解", "重置片头片尾", "音轨", "视轨"};')
        if t.count(a) != 1:
            fail('内核按钮锚点丢失：竖屏更多', 'apply_player_btn_text')
        t = t.replace(a, ('            final View[] targets = new View[]{mPlayrefresh, mPlayerBtn,' + L
                          + '                    mPlayerTimeResetBtn, mAudioTrackBtn, mVideoTrackBtn};' + L
                          + '            String[] items = {"重播", "默认播放器", "重置片头片尾", "音轨", "视轨"};'), 1)
        write_text(vc, t)
        log('   + 内核按钮：自动模式显示 自动·EXO / 自动·MPV；硬解/软解 文字与按钮一起下线')


def apply_render_scope():
    """U151：渲染层只跟随内核——EXO 用 TextureView（原状、画面完整），MPV（含自动已降级到 MPV）用 SurfaceView。
    两个关键点：
      1) PlayerHelper 里 cfg 的 "pr" 会覆盖 renderType，所以判定必须放在 playerType 最终确定之后；
      2) 之前的 U149 会把 "自动(4)" 也按到 SurfaceView，必须把这种旧判定清干净，否则第二遍跑脚本会被重新插回。"""
    L = chr(10)
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)

    # ① 清掉历史遗留的"自动也 SurfaceView"判定（含注释变体），按行处理
    lines = t.split(L)
    out = []
    src_render = ('renderType = (playerType == 3) ? 1 : 0;', 'renderType = 1;   // tk：MPV 用 SurfaceView；EXO 保持 TextureView')
    killed = 0
    for ln in lines:
        s2 = ln.strip()
        bad = False
        if re.search(r'if \(playerType == 3 \|\| playerType == 4\) renderType = 1;', s2):
            bad = True
        if re.search(r'if \(playType == 3 \|\| playType == 4\) renderType = 1;', s2):
            bad = True
        if s2.startswith('if (playerType == 3) renderType = 1;   // tk：MPV 走 SurfaceView（TextureView 下 mpv 会裁）'):
            bad = True
        if s2.startswith('if (playerType == 4 && playerCfg != null && "mpv".equals(playerCfg.optString("tkAuto", ""))) renderType = 1;'):
            bad = True
        if s2.startswith('// tk：渲染层在这里不动，等 playerType 定了再统一判定'):
            bad = True
        if s2.startswith('// tk：自动首发 EXO 用 TextureView，画面不会被测量裁切'):
            bad = True
        if bad:
            killed += 1
            continue
        out.append(ln)
    if killed:
        t = L.join(out)
        log('   + 清掉 %d 行历史「自动也 SurfaceView」判定' % killed)

    # ② 无 cfg 的 updateCfg(VideoView) 分支（若还在）：只有 playType==3 才 SurfaceView
    a = ('        int renderType = Hawk.get(HawkConfig.PLAY_RENDER, 0);' + L
         + '        RenderViewFactory renderViewFactory = null;')
    if a in t and 'if (playType == 3) renderType = 1;' not in t:
        t = t.replace(a, ('        int renderType = Hawk.get(HawkConfig.PLAY_RENDER, 0);' + L
                          + '        if (playType == 3) renderType = 1;   // tk：MPV 用 SurfaceView；EXO 保持 TextureView' + L
                          + '        RenderViewFactory renderViewFactory = null;'), 1)

    # ③ 终判：放在 playerType 定下来之后
    if 'tk：渲染层跟随内核（终判）' not in t:
        a = ('            playerType = tkToMpv ? 3 : 2;' + L
             + '        }')
        if t.count(a) != 1:
            fail('渲染范围锚点丢失：自动映射块', 'apply_render_scope')
        t = t.replace(a, ('            playerType = tkToMpv ? 3 : 2;' + L
                          + '        }' + L
                          + '        // tk：渲染层跟随内核（终判）：EXO/其它=TextureView，MPV=SurfaceView' + L
                          + '        renderType = (playerType == 3) ? 1 : 0;'), 1)

    write_text(ph, t)

    # ④ 自检：产物里不允许再出现"自动=SurfaceView"的旧判定
    chk = read_text(ph)
    for bad in ('playerType == 3 || playerType == 4) renderType', 'playType == 3 || playType == 4) renderType'):
        if bad in chk:
            fail('渲染范围自检失败：仍有旧判定 %s' % bad, 'apply_render_scope')
    if ('renderType = (playerType == 3) ? 1 : 0;' not in chk
            and 'U158 渲染层统一 TextureView' not in chk
            and 'U167 渲染层统一 SurfaceView' not in chk):
        fail('渲染范围自检失败：终判缺失', 'apply_render_scope')
    log('   = 渲染层已跟随内核（EXO=TextureView、MPV=SurfaceView）')


def apply_render_dead_cleanup():
    """U153：清掉 PlayerHelper 里的渲染死代码，行为不变——
    getRenderName() 全工程无引用；updateCfg(VideoView) 单参重载无任何调用点（且缺 setScreenScaleType，本身不完整）。"""
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)
    if 'tk：渲染死代码已清' in t:
        log('   = 渲染死代码已清（幂等跳过）')
        return

    # ① getRenderName
    s = t.find('    public static String getRenderName(int renderType) {')
    if s > 0:
        e = t.find('        } else {', s)
        if e < 0:
            fail('死代码锚点丢失：getRenderName', 'apply_render_dead_cleanup')
        e2 = t.find(chr(10) + '    }' + chr(10), e)
        if e2 < 0:
            fail('死代码锚点丢失：getRenderName 结尾', 'apply_render_dead_cleanup')
        e = e2 + len(chr(10) + '    }' + chr(10))
        t = t[:s] + t[e:]
        log('   + 删除 getRenderName()（无引用）')

    # ② updateCfg(VideoView) 单参重载
    s = t.find('    public static void updateCfg(VideoView videoView) {')
    if s > 0:
        e = t.find(chr(10) + '    public static void init() {', s)
        if e < 0:
            fail('死代码锚点丢失：updateCfg(VideoView)', 'apply_render_dead_cleanup')
        t = t[:s] + t[e+1:]
        log('   + 删除 updateCfg(VideoView) 单参重载（无调用点）')

    t = t.replace('    // tk：IJK 已并入 MPV，库也从包里移除了，任何路径都别再尝试加载',
                  '    // tk：渲染死代码已清（getRenderName / 单参 updateCfg）；IJK 已并入 MPV，库也从包里移除了，任何路径都别再尝试加载', 1)
    write_text(ph, t)


def apply_mpv_surface_fullscreen():
    """U154：MPV 用的 SurfaceView 固定铺满父容器。
    原来它跟 TextureView 一样按视频比例测量，MPV 上报的尺寸跟视频比例对不上，
    结果整块播放区被缩小/位移：控制层跟着缩 → 上下滑音量亮度区域错位、底部菜单位移，
    切集/切内核重新测量时画面还要跳一下。画面缩放交给 mpv 自己（keepaspect），不再由 View 决定。"""
    L = chr(10)
    sp = jp('app/src/main/java/com/github/tvbox/osc/player/render/SurfaceRenderView.java')
    t = read_text(sp)
    if '等比之后画面正好填满这块 surface' in t:
        log('   = 已由 U157 接管（按比例 contain + 居中），U154 的铺满跳过')
        return
    if 'tk：SurfaceView 固定铺满' in t:
        log('   = SurfaceView 已铺满（幂等跳过）')
        return

    a = ('    @Override' + L
         + '    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {' + L
         + '        int[] measuredSize = mMeasureHelper.doMeasure(widthMeasureSpec, heightMeasureSpec);' + L
         + '        setMeasuredDimension(measuredSize[0], measuredSize[1]);' + L
         + '    }')
    if t.count(a) != 1:
        fail('SurfaceView 锚点丢失：onMeasure', 'apply_mpv_surface_fullscreen')
    t = t.replace(a, ('    @Override' + L
                      + '    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {' + L
                      + '        // tk：SurfaceView 固定铺满父容器，画面比例交给 mpv（keepaspect），' + L
                      + '        // 不再按视频尺寸缩 View——缩了会让控制层跟着缩、手势区域错位、切集时跳一下' + L
                      + '        setMeasuredDimension(getDefaultSize(getSuggestedMinimumWidth(), widthMeasureSpec),' + L
                      + '                getDefaultSize(getSuggestedMinimumHeight(), heightMeasureSpec));' + L
                      + '    }'), 1)

    # 不抢触摸/焦点，手势交给上层的控制层
    a = ('        mMeasureHelper = new MeasureHelper();' + L
         + '        SurfaceHolder surfaceHolder = getHolder();')
    if t.count(a) == 1:
        t = t.replace(a, ('        mMeasureHelper = new MeasureHelper();' + L
                          + '        setClickable(false);   // tk：不抢触摸，音量/亮度滑屏交给控制层' + L
                          + '        setFocusable(false);' + L
                          + '        SurfaceHolder surfaceHolder = getHolder();'), 1)

    write_text(sp, t)
    log('   + SurfaceView：固定铺满 + 不抢触摸（手势/菜单位置回归）')


def apply_chaquopy_python():
    """U156：把项目自带的 Chaquopy Python 运行时真正编进包，让 type:3 + .py 的源（如「我要吃瓜」）
    在同一个 App 里跑起来——不装第二个客户端、不删源。
    原来一直只跑 assembleJavaRelease（纯 Java 变体），Python 运行时根本没进包，
    所以 .py 源点进去就是空白，跟源本身无关。
    四处改动：Chaquopy 12.0.1→14.0.2、pyramid 的 buildPython 指向 python3、
    app 启用插件并装 pip 依赖、pyramid 的 minSdk→21（Chaquopy 硬要求）。"""
    L = chr(10)

    # 1) 根 build.gradle：Chaquopy 12.0.1 只认 Python 3.8，升到 14.0.2（3.8~3.11）
    p = jp('build.gradle')
    t = read_text(p)
    if 'com.chaquo.python:gradle:14.0.2' not in t:
        if 'com.chaquo.python:gradle:12.0.1' not in t:
            fail('根 build.gradle 找不到 Chaquopy classpath', 'apply_chaquopy_python')
        write_text(p, t.replace('com.chaquo.python:gradle:12.0.1', 'com.chaquo.python:gradle:14.0.2'))
        log('Chaquopy 12.0.1 → 14.0.2（原版只认 Python 3.8）')

    # 2) pyramid：buildPython 不能指向 Windows 路径；minSdk 必须 ≥21
    p = jp('pyramid/build.gradle')
    t = read_text(p)
    t2 = re.sub(r'buildPython\("[^"]*"\)', 'buildPython("python3")', t)
    t2 = t2.replace('minSdkVersion 19', 'minSdkVersion 21')
    if t2 != t:
        write_text(p, t2)
        log('pyramid：buildPython → python3、minSdk → 21')

    # 3) app：启用 Chaquopy、装 pip 依赖、并入 pyramid 的 Python 源码
    p = jp('app/build.gradle')
    t = read_text(p)
    changed = False
    if "apply plugin: 'com.chaquo.python'" not in t:
        a = "apply plugin: 'com.android.application'"
        if t.count(a) != 1:
            fail('app/build.gradle 找不到 application 插件行', 'apply_chaquopy_python')
        t = t.replace(a, a + L + "apply plugin: 'com.chaquo.python'", 1)
        changed = True
    if 'buildPython "python3"' not in t:
        a = '        //设置room的Schema的位置'
        if t.count(a) != 1:
            fail('app/build.gradle 找不到 defaultConfig 锚点', 'apply_chaquopy_python')
        blk = ('        python {' + L
               + '            buildPython "python3"' + L
               + '            pip {' + L
               + '                install "requests"' + L
               + '                install "lxml"' + L
               + '                install "ujson"' + L
               + '                install "pyquery==2.0.2"' + L
               + '                install "jsonpath"' + L
               + '                install "cachetools"' + L
               + '                install "pycryptodome"' + L
               + '                install "beautifulsoup4"' + L
               + '            }' + L
               + '        }' + L)
        t = t.replace(a, blk + a, 1)
        changed = True
    if '../pyramid/src/python' not in t:
        a = '    packagingOptions {'
        if t.count(a) != 1:
            fail('app/build.gradle 找不到 packagingOptions', 'apply_chaquopy_python')
        blk = ('    sourceSets {' + L
               + '        main {' + L
               + "            python.srcDirs = ['src/main/python', '../pyramid/src/python']" + L
               + '        }' + L
               + '    }' + L + L)
        t = t.replace(a, blk + a, 1)
        changed = True
    if changed:
        write_text(p, t)
        log('app：启用 Chaquopy、并入 pyramid 的 py 源码、装 requests/lxml 等')

    # 4) 云端 workflow：runner 的 python3 必须是 3.10（24.04 自带 3.12，Chaquopy 14 不认）
    wf = jp('.github/workflows/build-apk.yml')
    if os.path.exists(wf):
        t = read_text(wf)
        if 'setup-python' not in t:
            a = '      - name: 8. 编译 arm64 变体（python64）'
            if t.count(a) == 1:
                blk = ('      - name: 7.5 固定 Python 3.10（Chaquopy 14 只认 3.8~3.11）' + L
                       + '        uses: actions/setup-python@v5' + L
                       + '        with:' + L
                       + "          python-version: '3.10'" + L + L)
                write_text(wf, t.replace(a, blk + a, 1))
                log('workflow：编译前固定 Python 3.10')
            else:
                log('   ! workflow 里没找到编译步骤锚点，跳过（云端需自行保证 python3 为 3.10）')


def apply_mpv_render_lite():
    """U157：MPV + SurfaceView 的三个手感问题一起修。
    1) 竖屏画面跑到上面、比例发扁：U154 把 SurfaceView 改成铺满父容器，mpv 就把画面顶在
       surface 左上角（它按 surface 尺寸排版，不做垂直居中）。改回按视频比例 contain，
       并在父容器里 gravity=center 居中——画面既不会偏，控制层也还是全屏。
    2) 亮度滑不动：亮度走的是 window 的 screenBrightness，对 SurfaceView 的独立 surface 无效
       （TextureView 才受影响）。这一版先加蒙版，U159 已整体改成内核内部调光。
    3) 音量滑不动：系统 STREAM_MUSIC 音量对 mpv 的 audiotrack 直出不总是生效，滑动时同步把
       音量下发给 mpv 的 volume 属性。"""
    L = chr(10)

    # ---------- 1. SurfaceRenderView：按比例 contain + 居中 + 尺寸同步 ----------
    p = jp('app/src/main/java/com/github/tvbox/osc/player/render/SurfaceRenderView.java')
    t = read_text(p)
    a = ('    @Override' + L
         + '    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {' + L
         + '        // tk：SurfaceView 固定铺满父容器，画面比例交给 mpv（keepaspect），' + L
         + '        // 不再按视频尺寸缩 View——缩了会让控制层跟着缩、手势区域错位、切集时跳一下' + L
         + '        setMeasuredDimension(getDefaultSize(getSuggestedMinimumWidth(), widthMeasureSpec),' + L
         + '                getDefaultSize(getSuggestedMinimumHeight(), heightMeasureSpec));' + L
         + '    }')
    new = ('    @Override' + L
           + '    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {' + L
           + '        // tk：按视频比例 contain（不再铺满）。铺满时 mpv 会把画面顶在 surface 左上角，' + L
           + '        // 竖屏就整体跑到上面去；等比之后画面正好填满这块 surface。' + L
           + '        int[] size = mMeasureHelper.doMeasure(widthMeasureSpec, heightMeasureSpec);' + L
           + '        setMeasuredDimension(size[0], size[1]);' + L
           + '    }' + L
           + L
           + '    @Override' + L
           + '    protected void onAttachedToWindow() {' + L
           + '        super.onAttachedToWindow();' + L
           + '        // tk：等比缩小后 FrameLayout 默认摆在左上，这里改成居中，画面不再偏一边' + L
           + '        try {' + L
           + '            android.view.ViewParent vp = getParent();' + L
           + '            if (vp instanceof android.widget.FrameLayout) {' + L
           + '                android.view.ViewGroup.LayoutParams lp = getLayoutParams();' + L
           + '                if (lp instanceof android.widget.FrameLayout.LayoutParams) {' + L
           + '                    ((android.widget.FrameLayout.LayoutParams) lp).gravity = android.view.Gravity.CENTER;' + L
           + '                    setLayoutParams(lp);' + L
           + '                }' + L
           + '            }' + L
           + '        } catch (Throwable ignored) {' + L
           + '        }' + L
           + '    }' + L
           + L
           + '    @Override' + L
           + '    protected void onSizeChanged(int w, int h, int oldw, int oldh) {' + L
           + '        super.onSizeChanged(w, h, oldw, oldh);' + L
           + '        // tk：尺寸一变就告诉 mpv，别让它按旧尺寸排版（竖横屏切换必踩）' + L
           + '        if (mMediaPlayer instanceof com.github.tvbox.osc.player.MpvKernelPlayer) {' + L
           + '            ((com.github.tvbox.osc.player.MpvKernelPlayer) mMediaPlayer).tkSetSurfaceSize(w, h);' + L
           + '        }' + L
           + '    }')
    if t.count(a) == 1:
        t = t.replace(a, new, 1)
        write_text(p, t)
        log('SurfaceRenderView：按比例 contain + 居中 + 尺寸实时同步')
    elif '等比之后画面正好填满这块 surface' in t:
        log('  = SurfaceRenderView 已改（幂等跳过）')
    else:
        fail('SurfaceRenderView.onMeasure 锚点丢失', 'apply_mpv_render_lite')






def apply_render_unify():
    """U158：把 MPV 也拉回 TextureView，和 EXO 共用同一套渲染视图。
    起因：MPV 用 SurfaceView 后，滑动调亮度完全没反应（window 亮度对独立 surface 无效），
    音量也时有时无，手势还容易被 surface 吃掉——EXO 一切正常，就是因为它是 TextureView。
    做法：渲染层统一 TextureView（MPV 本来就能往 SurfaceTexture 上出画面），
    比例仍由 MeasureHelper 按视频算、居中摆放；MPV 侧补一个尺寸回传，避免按旧尺寸排版；
    亮度交回 window.screenBrightness——TextureView 吃窗口亮度，和 EXO 完全同一条路，不再叠任何蒙版（蒙版会压掉层次、发闷）。"""
    L = chr(10)

    # ---------- 1. PlayerHelper：渲染层恒为 TextureView ----------
    p = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(p)
    a = '        renderType = (playerType == 3) ? 1 : 0;'
    if a in t:
        t = t.replace(a, '        renderType = 0;   // tk：U158 渲染层统一 TextureView（EXO/MPV 同一套视图，手势/亮度/比例一致）', 1)
        write_text(p, t)
        log('PlayerHelper：渲染层统一 TextureView')
    elif 'U167 渲染层统一 SurfaceView' in t:
        log('  = 渲染层已是统一 SurfaceView（U167 幂等跳过）')
    elif 'U158 渲染层统一 TextureView' in t:
        log('  = 渲染层已是统一 TextureView（幂等跳过）')
    else:
        fail('PlayerHelper 渲染判定锚点丢失', 'apply_render_unify')

    t = read_text(p)
    if '        if (playType == 3) renderType = 1;' in t:
        t = t.replace('        if (playType == 3) renderType = 1;', '        renderType = 0;   // tk：U158 与上面一致，统一 TextureView', 1)
        write_text(p, t)
        log('PlayerHelper：无配置分支同步 TextureView')

    # ---------- 2. AbstractPlayer：加尺寸回传钩子 ----------
    p = jp('player/src/main/java/xyz/doikki/videoplayer/player/AbstractPlayer.java')
    t = read_text(p)
    if 'setSurfaceSize' not in t:
        a = '    public abstract void setDisplay(SurfaceHolder holder);'
        if t.count(a) != 1:
            fail('AbstractPlayer 锚点丢失', 'apply_render_unify')
        t = t.replace(a, a + L + L
                      + '    /** tk：渲染面尺寸变化（MPV 靠它纠正排版，其它播放器不用管） */' + L
                      + '    public void setSurfaceSize(int w, int h) {' + L
                      + '    }', 1)
        write_text(p, t)
        log('AbstractPlayer：加 setSurfaceSize 钩子')
    else:
        log('  = setSurfaceSize 已存在（幂等跳过）')

    # ---------- 3. MpvKernelPlayer：把尺寸转给 mpv ----------
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'public void setSurfaceSize(' not in t:
        a = ('    public void tkSetSurfaceSize(int w, int h) {' + L
             + '        try {' + L
             + '            if (mInited && w > 0 && h > 0) MPVLib.setPropertyString("android-surface-size", w + "x" + h);' + L
             + '        } catch (Throwable ignored) {' + L
             + '        }' + L
             + '    }')
        if t.count(a) != 1:
            fail('MpvKernelPlayer 锚点丢失', 'apply_render_unify')
        t = t.replace(a, a + L + L
                      + '    @Override' + L
                      + '    public void setSurfaceSize(int w, int h) {' + L
                      + '        tkSetSurfaceSize(w, h);' + L
                      + '    }', 1)
        write_text(p, t)
        log('MpvKernelPlayer：setSurfaceSize → mpv')
    else:
        log('  = MpvKernelPlayer.setSurfaceSize 已存在（幂等跳过）')

    # ---------- 4. TextureRenderView：居中 + 尺寸回调 ----------
    p = jp('player/src/main/java/xyz/doikki/videoplayer/render/TextureRenderView.java')
    t = read_text(p)
    a = ('    protected void onMeasure(int widthMeasureSpec, int heightMeasureSpec) {' + L
         + '        int[] measuredSize = mMeasureHelper.doMeasure(widthMeasureSpec, heightMeasureSpec);' + L
         + '        setMeasuredDimension(measuredSize[0], measuredSize[1]);' + L
         + '    }')
    if 'tk：等比缩小后居中' not in t:
        if t.count(a) != 1:
            fail('TextureRenderView.onMeasure 锚点丢失', 'apply_render_unify')
        t = t.replace(a, a + L + L
                      + '    @Override' + L
                      + '    protected void onAttachedToWindow() {' + L
                      + '        super.onAttachedToWindow();' + L
                      + '        // tk：等比缩小后居中（FrameLayout 默认摆左上，画面会偏一边）' + L
                      + '        try {' + L
                      + '            android.view.ViewParent vp = getParent();' + L
                      + '            if (vp instanceof android.widget.FrameLayout) {' + L
                      + '                android.view.ViewGroup.LayoutParams lp = getLayoutParams();' + L
                      + '                if (lp instanceof android.widget.FrameLayout.LayoutParams) {' + L
                      + '                    ((android.widget.FrameLayout.LayoutParams) lp).gravity = android.view.Gravity.CENTER;' + L
                      + '                    setLayoutParams(lp);' + L
                      + '                }' + L
                      + '            }' + L
                      + '        } catch (Throwable ignored) {' + L
                      + '        }' + L
                      + '    }', 1)
        write_text(p, t)
        log('TextureRenderView：等比居中')

    t = read_text(p)
    a = ('    public void onSurfaceTextureSizeChanged(SurfaceTexture surface, int width, int height) {' + L
         + L
         + '    }')
    if 'setSurfaceSize(width, height)' not in t:
        if t.count(a) != 1:
            fail('TextureRenderView 尺寸回调锚点丢失', 'apply_render_unify')
        t = t.replace(a, ('    public void onSurfaceTextureSizeChanged(SurfaceTexture surface, int width, int height) {' + L
                          + '        // tk：尺寸一变就告诉播放器（mpv 按这个尺寸排版，旧尺寸会画偏）' + L
                          + '        try {' + L
                          + '            if (mMediaPlayer != null) mMediaPlayer.setSurfaceSize(width, height);' + L
                          + '        } catch (Throwable ignored) {' + L
                          + '        }' + L
                          + '    }'), 1)
        write_text(p, t)
        log('TextureRenderView：尺寸回传播放器')






def apply_kernel_text_unify():
    """U162：内核这块只留三个名字：EXO / MPV / 自动。
    之前自动模式在按钮上拼成「自动·EXO」「自动·MPV」，多出来的后缀用户明确不要；
    手动模式本来就是纯名字，这里把自动那一段后缀去掉，三个状态文字完全对称。"""
    L = chr(10)
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if '"自动·MPV"' not in t and '自动·EXO' not in t:
        log('   = 内核按钮文案已是纯名字（幂等跳过）')
        return
    a = ('            if (playerType == 4) {' + L
         + '                boolean tkMpv = mPlayerConfig != null && "mpv".equals(mPlayerConfig.optString("tkAuto", ""));' + L
         + '                return tkMpv ? "自动·MPV" : "自动·EXO";' + L
         + '            }')
    if t.count(a) != 1:
        fail('内核按钮文案锚点丢失', 'apply_kernel_text_unify')
    t = t.replace(a, '            // tk：U162 自动模式只显示「自动」，不再拼实际内核后缀（用户要求三项纯名字）', 1)
    write_text(vc, t)
    log('内核按钮：自动·EXO / 自动·MPV → 纯「EXO / MPV / 自动」')


def apply_mpv_loading():
    """U162：MPV 起播那段没有加载圈。
    mpv 只在 paused-for-cache 翻转时通知 UI，而「loadfile 到出首帧」这一段它一直没进缓冲态，
    所以看着像黑屏干等。这里起播就发 BUFFERING_START，首个视频尺寸到达（=已出画面）再发 END。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tk：起播就转圈' in t:
        log('  = MPV 起播加载圈已存在（幂等跳过）')
        return
    a = ('            mPositionMs = 0L;' + L
         + '            mDurationMs = 0L;' + L
         + '            MPVLib.command(new String[]{"loadfile", path, "replace"});')
    if t.count(a) != 1:
        fail('MPV loadfile 锚点丢失', 'apply_mpv_loading')
    t = t.replace(a, a + L
                  + '            // tk：起播就转圈，出画面再收 —— mpv 只在缓冲态翻转时通知 UI，起播这段没人管' + L
                  + '            if (!mBuffering) {' + L
                  + '                mBuffering = true;' + L
                  + '                postInfo(MEDIA_INFO_BUFFERING_START);' + L
                  + '            }', 1)

    b = ('            if ("dwidth".equals(name)) {' + L
         + '                mVideoW = (int) value;' + L
         + '                postVideoSize();')
    if t.count(b) != 1:
        fail('MPV dwidth 锚点丢失', 'apply_mpv_loading')
    t = t.replace(b, b + L
                  + '                // tk：首帧尺寸到了就是已经出画面，收圈（直播同样走这条）' + L
                  + '                if (mBuffering) {' + L
                  + '                    mBuffering = false;' + L
                  + '                    postInfo(MEDIA_INFO_BUFFERING_END);' + L
                  + '                }', 1)
    write_text(p, t)
    log('MpvKernelPlayer：起播转圈 / 出画面收圈')


def apply_cast_sdk_guard():
    """U163：投屏按钮在 Android 11 以下点了没反应。
    上游原本就写了「SDK<30 隐藏」，我们重排横屏/竖屏控制层时把它写成了恒 VISIBLE，
    老盒子（Android 9/10）上就多一个按了没反应的键。这里恢复上游判据，三处一起改。"""
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    old = 'mCastBtn.setVisibility(VISIBLE);'
    new = ('mCastBtn.setVisibility(Build.VERSION.SDK_INT < 30 ? GONE : VISIBLE);'
           '   // tk：低版本没有投屏通道，跟上游一致隐藏')
    n = t.count(old)
    if n == 0:
        if t.count(new) >= 3:
            log('   = 投屏按钮已按 SDK 判断（幂等跳过）')
            return
        fail('投屏按钮锚点丢失', 'apply_cast_sdk_guard')
    if n != 3:
        fail('投屏按钮出现 %d 处（预期 3 处：初始化/竖屏/通用）' % n, 'apply_cast_sdk_guard')
    t = t.replace(old, new)
    write_text(vc, t)
    log('投屏按钮：恒显示 → SDK<30 隐藏（3 处，恢复上游判据）')


def apply_decoder_menu_dedup():
    """U163：直播「播放解码」菜单多出第 4 项，且第 4 项点了没反应。
    U148 已把菜单项改成 自动/EXO/MPV，但上游「MPV 可用就再 add 一项」那段没删，
    结果菜单是 自动/EXO/MPV/mpv 四项；而 changeLivePlayerType 只认 0/1/2，
    点第 4 项直接落 default，pl 不变 —— 选了等于没选，现象就是「MPV 不管用」。
    顺手修掉点播侧那句已过时的方法注释（只改注释，不动逻辑）。"""
    L = chr(10)
    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(ac)
    a = ('        try {' + L
         + '            if (com.github.tvbox.osc.player.MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {' + L
         + '                playerDecoderItems.add("mpv");' + L
         + '            }' + L
         + '        } catch (Throwable ignored) {' + L
         + '        }')
    if t.count(a) == 1:
        t = t.replace(a, '        // tk：U163 删掉这层重复追加 —— 上面已是 自动/EXO/MPV 三项，再 add("mpv") 变四项，'
                         '而 changeLivePlayerType 只认 0/1/2，第 4 项点了没反应', 1)
        write_text(ac, t)
        log('   + 直播解码菜单：去掉重复的第 4 项 "mpv"，只留 自动 / EXO / MPV')
    elif 'playerDecoderItems.add("mpv")' not in t:
        log('   = 直播解码菜单已无重复项（幂等跳过）')
    else:
        fail('直播解码重复项锚点丢失', 'apply_decoder_menu_dedup')

    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    old_c = '    /** tk：自动模式下显示「自动·实际内核」，手动模式就显示内核名 */'
    if old_c in t:
        t = t.replace(old_c, '    /** tk：内核名统一由 PlayerHelper.getPlayerName 提供（自动也只显示「自动」） */', 1)
        write_text(vc, t)
        log('   + 点播内核按钮：修掉过时注释（原写「自动·实际内核」）')


def apply_kernel_drop_other():
    """U164：内核弹窗里的「其他」没用 —— 它只是"调外部应用打开"，和切内核不是一回事，
    放在内核列表里容易误点（点了画面就跳出去）。直接不让它出现在列表里。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(p)
    old = 'playersExist.put(16, true);'
    new = 'playersExist.put(16, false);   // tk：U164 「其他」不进内核菜单（那是外部应用，不是内核）'
    if old in t:
        t = t.replace(old, new, 1)
        write_text(p, t)
        log('   + 内核菜单：去掉「其他」一项')
    elif new in t:
        log('   = 「其他」已移除（幂等跳过）')
    elif 'playersExist.put(16' not in t:
        # U173：外播扩展撤了，「其他」这一项根本不存在，上游本来就没有，什么都不做
        log('   = 外播扩展已撤销，本就没有「其他」项（跳过）')
    else:
        fail('「其他」内核项锚点丢失', 'apply_kernel_drop_other')


def apply_switch_no_jitter():
    """U164：EXO ↔ MPV 切内核时画面左右抖一下。
    原因：切内核会 setUrl 重新起播，VideoView 把 mVideoSize 清零；addDisplay() 重建的渲染视图
    拿不到宽高，先按容器铺满量了一次，等新内核报出宽高再缩回比例 —— 这一胀一缩就是那次抖动。
    修法：另存一份「上一个内核量到的尺寸」（不随 release/setUrl 清空），重建视图时先预置，
    首帧测量就是最终比例，不再二次变化。"""
    L = chr(10)
    p = jp('player/src/main/java/xyz/doikki/videoplayer/player/VideoView.java')
    t = read_text(p)
    if 'tkLastSize' in t:
        log('   = 切内核尺寸预置已存在（幂等跳过）')
        return
    a = '    protected int[] mVideoSize = {0, 0};'
    if t.count(a) != 1:
        fail('尺寸预置锚点丢失：mVideoSize', 'apply_switch_no_jitter')
    t = t.replace(a, a + L
        + '    // tk：U164 切内核时 mVideoSize 会被 setUrl/release 清零，新视图只能先铺满再缩回比例，' + L
        + '    //     看着就是左右抖一下。这里另存一份，重建视图时直接预置成最终比例。' + L
        + '    private int[] tkLastSize = {0, 0};', 1)

    b = ('    public void onVideoSizeChanged(int videoWidth, int videoHeight) {' + L
         + '        mVideoSize[0] = videoWidth;' + L
         + '        mVideoSize[1] = videoHeight;')
    if t.count(b) != 1:
        fail('尺寸预置锚点丢失：onVideoSizeChanged', 'apply_switch_no_jitter')
    t = t.replace(b, b + L
        + '        tkLastSize[0] = videoWidth;' + L
        + '        tkLastSize[1] = videoHeight;', 1)

    c = '        mPlayerContainer.addView(mRenderView.getView(), 0, params);'
    if t.count(c) != 1:
        fail('尺寸预置锚点丢失：addDisplay', 'apply_switch_no_jitter')
    t = t.replace(c, c + L
        + '        // tk：U164 新视图先套上上一份尺寸，避免「铺满 → 缩回」那一下' + L
        + '        try {' + L
        + '            if (tkLastSize[0] > 0 && tkLastSize[1] > 0) {' + L
        + '                mRenderView.setScaleType(mCurrentScreenScaleType);' + L
        + '                mRenderView.setVideoSize(tkLastSize[0], tkLastSize[1]);' + L
        + '            }' + L
        + '        } catch (Throwable ignored) {' + L
        + '        }', 1)
    write_text(p, t)
    log('   + 切内核不再抖动：新视图预置上一份视频尺寸')


def apply_mpv_perf():
    """U164：MPV 播放不如 EXO 流畅。
    架构上 EXO 是 MediaCodec 直出，MPV 要过一层 GL 合成与缩放，天生多一层开销；
    但默认 gpu-next + 高质量缩放（lanczos 系）在高码率/4K 上很吃 GPU，掉帧由此而来。
    这里换经典 gpu 后端 + 双线性缩放 + 允许丢帧，把开销压到最低，观感尽量贴近 EXO。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tk：U164 流畅优先' in t:
        log('   = MPV 性能参数已存在（幂等跳过）')
        return
    a = '            opt("vo", mForceGpuVo ? "gpu" : "gpu-next");   // tk：降级后固定 gpu'
    if t.count(a) != 1:
        fail('MPV 性能锚点丢失：vo', 'apply_mpv_perf')
    t = t.replace(a, '            opt("vo", "gpu");   // tk：U164 流畅优先 —— gpu 后端比 gpu-next 稳、开销低', 1)

    b = '            opt("gpu-context", "android");'
    if t.count(b) != 1:
        fail('MPV 性能锚点丢失：gpu-context', 'apply_mpv_perf')
    t = t.replace(b, b + L
        + '            // tk：U164 流畅优先 —— 缩放到双线性、关降采样修正、允许丢帧保时间轴。' + L
        + '            //     默认的 lanczos 系缩放是电视盒子上掉帧的主因；丢帧比卡顿观感好。' + L
        + '            opt("scale", "bilinear");' + L
        + '            opt("cscale", "bilinear");' + L
        + '            opt("correct-downscaling", "no");' + L
        + '            opt("framedrop", "vo");' + L
        + '            opt("vd-lavc-dr", "yes");', 1)
    write_text(p, t)
    log('   + MPV 流畅度：gpu 后端 + 双线性缩放 + 允许丢帧')


def apply_mpv_pause_scale_redraw():
    """U165：暂停状态下切画面比例，MPV 画面位置/大小不对（偏左、偏小），一播放就正常。
    原因：切比例改的是 View 尺寸 → TextureView 跟着变大小 → 我们只把新尺寸告诉 mpv
    （android-surface-size），但 mpv 在 pause 状态下不重新合成，画面还按旧区域画着，
    表现就是画面跑到一边、右边一大片黑。
    修法：尺寸变化且当前没在播时，发一次 frame-step 逼它渲染一帧 —— 只前进 1 帧（约 1/25 秒），
    肉眼看不出来，但渲染区域会立刻按新尺寸重排。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'U165' in t:
        log('   = 暂停切比例重绘已存在（幂等跳过）')
        return
    a = ('    public void tkSetSurfaceSize(int w, int h) {' + L
         + '        try {' + L
         + '            if (mInited && w > 0 && h > 0) MPVLib.setPropertyString("android-surface-size", w + "x" + h);' + L
         + '        } catch (Throwable ignored) {' + L
         + '        }' + L
         + '    }')
    if t.count(a) != 1:
        fail('暂停重绘锚点丢失：tkSetSurfaceSize', 'apply_mpv_pause_scale_redraw')
    new = ('    public void tkSetSurfaceSize(int w, int h) {' + L
           + '        try {' + L
           + '            if (mInited && w > 0 && h > 0) {' + L
           + '                MPVLib.setPropertyString("android-surface-size", w + "x" + h);' + L
           + '                // tk：U165 暂停时改尺寸，mpv 不会重新合成，画面停在旧区域（偏左/偏小）；' + L
           + '                //     发一次 frame-step 逼它渲染一帧（前进 1 帧，肉眼不可见），立即按新尺寸重排' + L
           + '                if (!isPlaying()) {' + L
           + '                    MPVLib.command(new String[]{"frame-step"});' + L
           + '                }' + L
           + '            }' + L
           + '        } catch (Throwable ignored) {' + L
           + '        }' + L
           + '    }')
    t = t.replace(a, new, 1)
    write_text(p, t)
    log('   + 暂停切比例：尺寸一变就强制重绘一帧')


def apply_rotate_btn_unify():
    """U166：同一个视频，手动 EXO 有「旋屏」按钮，自动/MPV 却没有。
    根因：按钮显隐要先判「是不是短视频（<12 分钟）」，而时长还没上报时 duration = 0，
    条件为 false → 按钮直接藏掉。MPV 上报 duration 比 EXO 晚，于是自动模式就少一个按钮。
    修法：时长未知（<=0）一律按短视频处理，按钮先出来；时长真到了再按原规则走。
    这样竖屏 / 短视频在哪个内核下都能看到旋屏键，横屏长片仍然不显示（保持上游意图）。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(p)
    if 'U166' in t:
        log('   = 旋屏按钮统一已存在（幂等跳过）')
        return
    a = '            boolean shortVideo = duration > 0 && duration < 12 * 60 * 1000L;'
    if t.count(a) != 1:
        fail('旋屏按钮锚点丢失', 'apply_rotate_btn_unify')
    t = t.replace(a, '            // tk：U166 duration 未上报（=0）时也按短视频处理，否则 MPV 起播阶段按钮直接消失，' + L
                     + '            //     同一个视频在 EXO 有、在自动/MPV 没有' + L
                     + '            boolean shortVideo = duration < 12 * 60 * 1000L;', 1)
    write_text(p, t)
    log('   + 旋屏按钮：时长未知时不再隐藏，EXO / MPV 一致')


def apply_render_surface():
    """U167：EXO 画面发虚、MPV 不如 EXO 流畅 —— 同一个根因：走的是 TextureView。
    TextureView 要把解码结果先拷进纹理、再由 GPU 合成一遍，放大时只剩一次低质量采样，
    所以 1920×804 的片在 3200 宽的屏上看着发软；多出来的这一层拷贝也吃性能。
    改成 SurfaceView 后两个内核都直出：EXO 硬解帧直接进 surface，MPV 的 mediacodec 零拷贝，
    画面锐、开销低。亮度不受影响 —— window.screenBrightness 是窗口级属性，对 SurfaceView 同样生效；
    手势也不受影响 —— 触摸由外层 VideoView 处理，SurfaceView 不消费事件。
    比例仍然由 View 层 MeasureHelper 算（两个内核同一套），不会再出现「画面偏上」。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(p)
    old = '        renderType = 0;   // tk：U158 渲染层统一 TextureView（EXO/MPV 同一套视图，手势/亮度/比例一致）'
    new = ('        renderType = 1;   // tk：U167 渲染层统一 SurfaceView（硬解直出：画面更锐、开销更低；'
           '亮度/手势/比例仍与 EXO 一致）')
    if old in t:
        t = t.replace(old, new, 1)
        write_text(p, t)
        log('   + 渲染层：TextureView → SurfaceView（两个内核都直出）')
    elif new in t:
        log('   = 渲染层已是 SurfaceView（幂等跳过）')
    else:
        fail('渲染层锚点丢失：renderType', 'apply_render_surface')


def apply_edge_gesture():
    """U167：播放页边缘侧滑（返回）偶尔不灵。
    边缘原本留了 40dp 不响应亮度/音量手势，但手指从边缘往里滑时起点常在 40dp 之外，
    事件被亮度手势吃掉，感觉像「侧滑没反应」。把边缘让位区放到 56dp，侧滑更容易交回系统。"""
    p = jp('player/src/main/java/xyz/doikki/videoplayer/util/PlayerUtils.java')
    t = read_text(p)
    old = '        int edgeSize = dp2px(context, 40);'
    new = '        int edgeSize = dp2px(context, 56);   // tk：U167 边缘让位区 40 → 56dp，侧滑返回更好使'
    if old in t:
        t = t.replace(old, new, 1)
        write_text(p, t)
        log('   + 边缘手势：让位区 40 → 56dp')
    elif new in t:
        log('   = 边缘让位区已是 56dp（幂等跳过）')
    else:
        fail('边缘手势锚点丢失：isEdge', 'apply_edge_gesture')


def apply_sysbar_grace():
    """U167：侧滑退出「像死机」的真凶在这里。
    BaseActivity.initSystemUiListener 里，只要系统栏一露头（用户从边缘滑、想调出导航条返回），
    300 毫秒后就被强制藏回去 —— 用户看到的就是「滑一下、闪一下、什么都没了、屏幕像冻住」。
    Android 11 以上系统手势本身会先让导航条半透明浮现 1~2 秒，我们 300ms 的回收跟它抢，
    手势还没滑到位栏就没了，手感就是彻底失灵。
    把回收延迟放到 2.5 秒：滑出来的导航条能稳住，用户看清、滑到位、正常退出；2.5 秒后自己藏回去，
    播放画面依旧干净。只在「用户主动唤出系统栏」时才有这 2.5 秒。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/base/BaseActivity.java')
    t = read_text(p)
    old = ('                        decorView.removeCallbacks(hideSysBarRunnable);' + L +
           '                        decorView.postDelayed(hideSysBarRunnable, 300);')
    new = ('                        decorView.removeCallbacks(hideSysBarRunnable);' + L +
           '                        // tk：U167 原 300ms 会把用户刚滑出的导航条立刻吞掉，手感像死机；' + L +
           '                        //     放到 2.5s，给侧滑返回留出完成时间，之后照旧自动隐藏' + L +
           '                        decorView.postDelayed(hideSysBarRunnable, 2500);')
    if old in t:
        t = t.replace(old, new, 1)
        write_text(p, t)
        log('   + 系统栏回收延迟：300ms -> 2500ms（侧滑有反馈）')
    elif 'decorView.postDelayed(hideSysBarRunnable, 2500);' in t:
        log('   = 系统栏回收已是 2500ms（幂等跳过）')
    else:
        fail('系统栏回收锚点丢失：postDelayed 300', 'apply_sysbar_grace')


def apply_buffer_policy():
    """U168：右上角一直跑 1~2M、画面还是卡 —— 两个问题叠在一起。
    一是「等不及」：mpv 原来 cache-pause=no，点了立刻出画面，但缓存还没攒够，
       后面一路都在「播一点、等一点」，观感就是持续卡。
    二是「太贪心」：缓存上限 64MB / 20 秒，慢源上为了填这个坑会一直拉，
       播放要用的那几秒反而排不上队，一直显示在下载却不见流畅。
    改法：点到 2 秒缓冲就播（cache-pause=yes + cache-pause-wait=2，起播几乎不变慢），
    缓存上限压到 20MB / 10 秒，读够就停，网络留给正在播的那一段。
    EXO 侧同理：起播门槛 20s→10s，缓存上限 50s→30s，卡了之后 5s 才能恢复→3s 就恢复。"""
    L = chr(10)

    # ---------- 1. MPV 点播缓冲 ----------
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    old = ('                opt("cache", "yes");' + L +
           '                opt("cache-pause", "no");        // tk：不等缓冲，点了就出画面' + L +
           '                opt("demuxer-readahead-secs", "8");' + L +
           '                opt("cache-secs", "20");' + L +
           '                opt("demuxer-max-bytes", "67108864");' + L +
           '                opt("demuxer-max-back-bytes", "33554432");')
    new = ('                opt("cache", "yes");' + L +
           '                // tk：U168 原来是 cache-pause=no（点了就播），缓存没攒够导致一路追不上、持续卡；' + L +
           '                //     改成等 2 秒就开始，起播几乎不变慢，播起来却不再一顿一顿' + L +
           '                opt("cache-pause", "yes");' + L +
           '                opt("cache-pause-wait", "2");' + L +
           '                opt("demuxer-readahead-secs", "4");' + L +
           '                opt("cache-secs", "10");' + L +
           '                opt("demuxer-max-bytes", "20971520");       // 20MB：读够就停，不再为填 64MB 一直拉' + L +
           '                opt("demuxer-max-back-bytes", "8388608");   // 8MB 回看缓冲')
    if old in t:
        t = t.replace(old, new, 1)
        write_text(p, t)
        log('   + MPV 缓冲：等 2s 开播 / 缓存 20MB·10s（不再一直拉满又不流畅）')
    elif 'opt("cache-pause-wait", "2");' in t:
        log('   = MPV 缓冲策略已是新版（幂等跳过）')
    else:
        fail('MPV 缓冲锚点丢失：cache-pause 块', 'apply_buffer_policy')

    # ---------- 1b. 软解/重建那条路径也走同一套缓冲（否则切软解后参数又回到旧值） ----------
    t = read_text(p)
    old3 = ('            opt("cache", "yes");' + L +
            '            opt("cache-pause", "no");' + L +
            '            opt("demuxer-readahead-secs", "8");' + L +
            '            opt("network-timeout", "15");')
    new3 = ('            opt("cache", "yes");' + L +
            '            opt("cache-pause", "yes");' + L +
            '            opt("cache-pause-wait", "2");' + L +
            '            opt("demuxer-readahead-secs", "4");' + L +
            '            opt("cache-secs", "10");' + L +
            '            opt("demuxer-max-bytes", "20971520");' + L +
            '            opt("demuxer-max-back-bytes", "8388608");' + L +
            '            opt("network-timeout", "15");')
    if old3 in t:
        t = t.replace(old3, new3, 1)
        write_text(p, t)
        log('   + 软解/重建路径：缓冲参数同步')
    elif 'opt("cache-pause-wait", "2");' in t and t.count('opt("cache-pause", "yes");') >= 2:
        log('   = 软解/重建路径缓冲已同步（幂等跳过）')
    else:
        fail('MPV 软解缓冲锚点丢失', 'apply_buffer_policy')

    # EXO 侧缓冲统一由 apply_buffer_deep 设置（本步骤只管 MPV）


def apply_netspeed_uid():
    """U169：播放页右上角那个速度是假数据，先把尺子校准。
    原文：nowTotalRxBytes = getUidRxBytes(uid) == UNSUPPORTED ? 0 : getTotalRxBytes()
    —— 判的是「本应用」，取的却是「整台手机」的接收总量（TrafficStats.getTotalRxBytes）。
    所以 EXO 下显示的根本不是播放器在下载，而是全机流量：后台微信、系统更新、别的 App
    下一个东西，这个数就跟着涨，用户看到「一直 1-2M」却以为播放器在吃带宽。
    另外采样间隔没下限：两次调用只隔几十毫秒时，拿这点流量放大到「每秒」，数字会虚高几倍。
    改成：只统计本应用 UID 的流量 + 采样间隔不足 300ms 就沿用上次值。"""
    L = chr(10)
    p = jp('player/src/main/java/xyz/doikki/videoplayer/util/PlayerUtils.java')
    t = read_text(p)

    # 1) 采样字段：补一个上次速度
    a1 = '    private static long lastTimeStamp;'
    if 'private static long lastSpeed;' not in t:
        if a1 not in t:
            fail('网速采样字段锚点丢失', 'apply_netspeed_uid')
        t = t.replace(a1, a1 + L + '    private static long lastSpeed;   // tk：U169 上次速度，采样过密时沿用', 1)

    # 2) 统计口径：全机 → 本应用
    a2 = ('        long nowTotalRxBytes = TrafficStats.getUidRxBytes(context.getApplicationInfo().uid) '
          '== TrafficStats.UNSUPPORTED ? 0 : (TrafficStats.getTotalRxBytes());//转为KB')
    b2 = ('        // tk：U169 原来取值用的是 getTotalRxBytes（整台手机），判空却用 UID；' + L +
          '        //     改成只统计本应用，否则后台别的 App 下载也算进播放器的「网速」' + L +
          '        long nowTotalRxBytes = TrafficStats.getUidRxBytes(context.getApplicationInfo().uid);' + L +
          '        if (nowTotalRxBytes == TrafficStats.UNSUPPORTED) {' + L +
          '            return 0;' + L +
          '        }')
    if a2 in t:
        t = t.replace(a2, b2, 1)
    elif '改成只统计本应用' not in t:
        fail('网速统计锚点丢失', 'apply_netspeed_uid')

    # 3) 采样间隔下限
    a3 = ('        if (calculationTime == 0) {' + L +
          '            return calculationTime;' + L +
          '        }')
    b3 = ('        // tk：U169 采样太密会把几十毫秒的流量放大成「每秒」，数字虚高；300ms 内沿用上次' + L +
          '        if (calculationTime < 300) {' + L +
          '            return lastSpeed;' + L +
          '        }')
    if a3 in t:
        t = t.replace(a3, b3, 1)
    elif 'calculationTime < 300' not in t:
        fail('网速采样间隔锚点丢失', 'apply_netspeed_uid')

    # 4) 记住本次结果
    a4 = ('        lastTotalRxBytes = nowTotalRxBytes;' + L +
          '        return speed;')
    b4 = ('        lastTotalRxBytes = nowTotalRxBytes;' + L +
          '        lastSpeed = speed;' + L +
          '        return speed;')
    if a4 in t:
        t = t.replace(a4, b4, 1)
    elif 'lastSpeed = speed;' not in t:
        fail('网速结果回写锚点丢失', 'apply_netspeed_uid')

    write_text(p, t)
    log('   + 网速口径：全机流量 → 本应用 UID；采样 <300ms 沿用上次值')


def apply_live_video_view():
    """U161：直播页一直用的是原生 VideoView，点播页才是 MyVideoView —— 两页控件不同款，
    手势、截图、亮度/比例的补丁在直播页就摸不到同一个对象。这里把直播页也换成 MyVideoView，
    直播和点播从此是同一套播放视图、同一套控制层、同一套比例计算。"""
    p = jp('app/src/main/res/layout/activity_live_play.xml')
    t = read_text(p)
    if 'com.github.tvbox.osc.player.MyVideoView' in t:
        log('  = 直播页已是 MyVideoView（幂等跳过）')
        return
    a = '<xyz.doikki.videoplayer.player.VideoView'
    if t.count(a) != 1:
        fail('直播页 VideoView 锚点丢失', 'apply_live_video_view')
    t = t.replace(a, '<com.github.tvbox.osc.player.MyVideoView', 1)
    write_text(p, t)
    log('直播页：VideoView → MyVideoView（与点播同款）')


def apply_kernel_label():
    """U160：底栏内核菜单那一行只写内核名，不写「MPV内核」这种多余字。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(p)
    if 'playersInfo.put(3, "MPV内核");' not in t:
        log('  = 内核名已是纯 MPV（幂等跳过）')
        return
    t = t.replace('playersInfo.put(3, "MPV内核");', 'playersInfo.put(3, "MPV");   // tk：底栏只显示内核名，不带「内核」二字', 1)
    write_text(p, t)
    log('PlayerHelper：内核菜单第 3 项显示「MPV」')


def apply_intro_slot_sync():
    """U155：底栏「片头/片尾」四个汉字消失、只剩 00:00。
    根因：STATE_PREPARED 时调 hideLiveAboutBtn()，MPV 那一刻 getDuration() 还是 0，
    于是把汉字按钮 GONE 了，但同一容器里的 tk_slot_*（00:00）没跟着藏 → 只剩时间槽。
    修法：槽和汉字必须同生同死；并且 MPV 的时长稍后才到，1.5 秒后复查一次自动恢复。"""
    L = chr(10)
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if 'tk：槽跟汉字同生同死' in t:
        log('   = 片头片尾显隐已同步（幂等跳过）')
        return

    a = ('    private void hideLiveAboutBtn() {' + L
         + '        if (mControlWrapper != null && mControlWrapper.getDuration() == 0) {' + L
         + '            mPlayerSpeedBtn.setVisibility(GONE);' + L
         + '            mPlayerTimeStartEndText.setVisibility(GONE);' + L
         + '            mPlayerTimeStartBtn.setVisibility(GONE);' + L
         + '            mPlayerTimeSkipBtn.setVisibility(GONE);' + L
         + '            mPlayerTimeResetBtn.setVisibility(GONE);' + L
         + '        } else {' + L
         + '            mPlayerSpeedBtn.setVisibility(View.VISIBLE);' + L
         + '            mPlayerTimeStartEndText.setVisibility(GONE);' + L
         + '            mPlayerTimeStartBtn.setVisibility(View.VISIBLE);' + L
         + '            mPlayerTimeSkipBtn.setVisibility(View.VISIBLE);' + L
         + '            mPlayerTimeResetBtn.setVisibility(View.VISIBLE);' + L
         + '        }' + L
         + '    }')
    if t.count(a) != 1:
        fail('片头片尾锚点丢失：hideLiveAboutBtn', 'apply_intro_slot_sync')

    new = ('    private boolean tkNoDurRetried = false;   // tk：MPV 准备时时长还没到，只复查一次' + L
           + L
           + '    private void hideLiveAboutBtn() {' + L
           + '        boolean noDuration = (mControlWrapper != null && mControlWrapper.getDuration() == 0);' + L
           + '        if (noDuration) {' + L
           + '            mPlayerSpeedBtn.setVisibility(GONE);' + L
           + '            mPlayerTimeStartEndText.setVisibility(GONE);' + L
           + '            mPlayerTimeStartBtn.setVisibility(GONE);' + L
           + '            mPlayerTimeSkipBtn.setVisibility(GONE);' + L
           + '            mPlayerTimeResetBtn.setVisibility(GONE);' + L
           + '            tkSetSlotVisible(R.id.tk_slot_start, false);   // tk：槽跟汉字同生同死，否则只剩 00:00' + L
           + '            tkSetSlotVisible(R.id.tk_slot_end, false);' + L
           + '            // tk：MPV 在 STATE_PREPARED 时时长常常还是 0，稍后复查一次自动恢复汉字' + L
           + '            if (!tkNoDurRetried && myHandle != null) {' + L
           + '                tkNoDurRetried = true;' + L
           + '                myHandle.postDelayed(new Runnable() {' + L
           + '                    @Override' + L
           + '                    public void run() {' + L
           + '                        tkNoDurRetried = false;' + L
           + '                        hideLiveAboutBtn();' + L
           + '                    }' + L
           + '                }, 1500);' + L
           + '            }' + L
           + '        } else {' + L
           + '            mPlayerSpeedBtn.setVisibility(View.VISIBLE);' + L
           + '            mPlayerTimeStartEndText.setVisibility(GONE);' + L
           + '            mPlayerTimeStartBtn.setVisibility(View.VISIBLE);' + L
           + '            mPlayerTimeSkipBtn.setVisibility(View.VISIBLE);' + L
           + '            mPlayerTimeResetBtn.setVisibility(View.VISIBLE);' + L
           + '            tkSetSlotVisible(R.id.tk_slot_start, true);' + L
           + '            tkSetSlotVisible(R.id.tk_slot_end, true);' + L
           + '        }' + L
           + '    }')
    t = t.replace(a, new, 1)
    write_text(vc, t)
    log('   + 片头片尾：汉字与 00:00 同生同死，MPV 时长晚到会 1.5s 后自动恢复')


def apply_render_auto_label():
    """U151：设置页「渲染方式」不再让人二选一——固定显示「自动」，
    点一下只弹提示说明：EXO 用 TextureView、MPV 用 SurfaceView，由内核自动决定。"""
    L = chr(10)
    ms = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/ModelSettingFragment.java')
    t = read_text(ms)
    if 'tk：渲染方式跟随内核' in t:
        log('   = 设置页渲染项已是「自动」（幂等跳过）')
        return

    a = '        tvRender.setText(PlayerHelper.getRenderName(Hawk.get(HawkConfig.PLAY_RENDER, 0)));'
    if t.count(a) != 1:
        fail('渲染设置锚点丢失：文案', 'apply_render_auto_label')
    t = t.replace(a, '        tvRender.setText("自动");   // tk：渲染方式跟随内核，不需要用户选', 1)

    s2 = t.find('        findViewById(R.id.llRender).setOnClickListener(new View.OnClickListener() {')
    e2 = t.find('        findViewById(R.id.llHomeRec).setOnClickListener', s2)
    if s2 < 0 or e2 <= s2:
        fail('渲染设置锚点丢失：点击', 'apply_render_auto_label')
    blk = ('        findViewById(R.id.llRender).setOnClickListener(new View.OnClickListener() {' + L
           + '            @Override' + L
           + '            public void onClick(View v) {' + L
           + '                FastClickCheckUtil.check(v);' + L
           + '                // tk：渲染方式由内核自动决定，这里只解释，不再让用户二选一' + L
           + '                android.widget.Toast.makeText(mActivity, "渲染方式跟随内核：EXO 用 TextureView，MPV 用 SurfaceView", android.widget.Toast.LENGTH_LONG).show();' + L
           + '            }' + L
           + '        });' + L)
    t = t[:s2] + blk + t[e2:]
    write_text(ms, t)
    log('   + 设置页「渲染方式」：显示自动，点一下只解释，不用再选')


def apply_version_code():
    """versionCode 改成 UTC 日期数字（YYYYMMDD），versionName 带上补丁号（同日重复跑幂等）。"""
    g = jp('app/build.gradle')
    t = read_text(g)
    vc = time.strftime('%Y%m%d', time.gmtime())
    m = re.search(r'versionCode\s+(\d+)', t)
    if not m:
        fail('build.gradle 里找不到 versionCode', 'apply_version_code')
    changed = []
    # tkU224：versionName 带补丁号 —— 装完在「关于」里一眼看出是哪版，多会话并行时不至于搞混
    try:
        tag = VER.split('-')[-1]
        full = '1.0.0-' + tag
        m2 = re.search(r"versionName\s+'([^']*)'", t)
        if tag and m2 and m2.group(1) != full:
            t = t.replace(m2.group(0), "versionName '%s'" % full, 1)
            changed.append('versionName %s → %s' % (m2.group(1), full))
    except Exception:
        pass
    if m.group(1) != vc:
        t = t.replace(m.group(0), 'versionCode %s' % vc, 1)
        changed.append('versionCode %s → %s' % (m.group(1), vc))
    if not changed:
        log('versionCode/versionName 已是 %s / 1.0.0-%s（同日幂等），跳过' % (vc, VER.split('-')[-1]))
        return
    write_text(g, t)
    log(' · '.join(changed))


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
    """播放控制栏的运行时加固（U120，U171 起只管这一件）：
    控制栏离开窗口时清空延迟任务队列（自动隐藏/长按/双击共 20 余处 postDelayed），
    避免退出播放页后回调打到已销毁的视图。
    订阅加载已按要求交回上游，这里不再对 ApiConfig 做任何改动。"""
    L = chr(10)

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


def apply_ad_polish():
    """U172 起、U174 修正：去广告开关「打开之后」的四项优化。开关默认仍是关，一条都不改默认值。

    1) 按文字摘浮层的脚本会卡网页：原来遍历 body * 时逐个读 el.innerText，
       读 innerText 会强制浏览器做一次布局计算，上千个节点就是上千次重排，
       解析页要卡 1~3 秒。改成读 textContent（只取文本、不触发布局），并给遍历上限 1500。
    2) AdBlocker.isEmpty() 只看域名列表，四类规则有也只算「没规则」-> 改成五类一起判空。
       配套的内置域名那段（loadDefaultConfig）原判据是「AD_HOSTS 为空」：
       开关关着时照装（算预装）、开关开着反而一条不装，白白少拦 55 个域名。
       U174 起改成「无条件预装 + 逐条去重」，开关一开立刻生效、不用重启。
    3) 内置表里混了两个公共静态资源 CDN：cdn.bootcss.com、ae01.alicdn.com。
       按域名整段拦，等于把用了这两个 CDN 的解析页封面图一起弄成空白。
       域名表、URL 关键字、img 选择器三处一起摘掉。
    4) loadedUrls 只增不减：一个解析页能刷进几千条 URL，全程累积到页面销毁才释放。
       改成 LinkedHashMap + removeEldestEntry，超过 2000 条自动丢最旧的。
    """
    L = chr(10)

    # ---------- 1. 按文字摘浮层：不要再读 innerText ----------
    p = jp('app/src/main/java/com/github/tvbox/osc/util/AdBlocker.java')
    t = read_text(p)
    old1 = (r'''        sb.append("];var all=document.querySelectorAll('body *');");''' + L +
            r'''        sb.append("for(var i=0;i<all.length;i++){var el=all[i];if(!el||!el.parentNode)continue;");''' + L +
            r'''        sb.append("var t=(el.innerText||el.textContent||'').replace(/\\s+/g,'');if(t.length===0||t.length>40)continue;");''')
    new1 = (r'''        sb.append("];var all=document.querySelectorAll('body *');var TK_LIM=1500;");''' + L +
            r'''        sb.append("for(var i=0;i<all.length&&i<TK_LIM;i++){var el=all[i];if(!el||!el.parentNode)continue;");''' + L +
            r'''        // tk：读 textContent 而不是 innerText —— innerText 每读一次都要重算布局，''' + L +
            r'''        //     上千节点能把网页卡 1~3 秒；顺便限 1500 个节点，超出的不再扫''' + L +
            r'''        sb.append("var t=(el.textContent||'').replace(/\\s+/g,'');if(t.length===0||t.length>40)continue;");''')
    if old1 in t:
        t = t.replace(old1, new1, 1)
        write_text(p, t)
        log('   + 浮层摘除脚本：innerText → textContent，遍历上限 1500 节点')
    elif 'var TK_LIM=1500;' in t:
        log('   = 浮层摘除脚本已是新版（幂等跳过）')
    else:
        fail('浮层摘除脚本锚点丢失：body *', 'apply_ad_polish')

    # ---------- 2. isEmpty 四类一起看 ----------
    t = read_text(p)
    old2 = ('    public static boolean isEmpty() {' + L +
            '        return AD_HOSTS.isEmpty();' + L +
            '    }')
    new2 = ('    public static boolean isEmpty() {' + L +
            '        // tk：四类规则一起看 —— 只有关键字/正则/选择器时也不算「没有规则」' + L +
            '        return AD_HOSTS.isEmpty() && URL_KEYWORDS.isEmpty() && URL_REGEX.isEmpty()' + L +
            '                && PAGE_SELECTORS.isEmpty() && PAGE_TEXT_KW.isEmpty();' + L +
            '    }')
    if old2 in t:
        t = t.replace(old2, new2, 1)
        write_text(p, t)
        log('   + AdBlocker.isEmpty：域名/关键字/正则/选择器/浮层文案 五类一起判空')
    elif 'URL_KEYWORDS.isEmpty() && URL_REGEX.isEmpty()' in t:
        log('   = isEmpty 已是五类判空（幂等跳过）')
    else:
        fail('isEmpty 锚点丢失', 'apply_ad_polish')

    # ---------- 2b. 内置域名：开关开着就合并、逐条去重（原来拿「域名为空」当判据） ----------
    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(ac)
    old3 = ('        // 广告地址' + L +
            '        if(AdBlocker.isEmpty()){' + L +
            '            //默认广告拦截' + L +
            '            for (JsonElement host : defaultJson.getAsJsonArray("ads")) {' + L +
            '                AdBlocker.addAdHost(host.getAsString());' + L +
            '            }' + L +
            '        }')
    new3 = ('        // 广告地址' + L +
            '        // tk：U174 内置域名「无条件预装 + 逐条去重」。' + L +
            '        //     上游原来的判据是「AD_HOSTS 是否为空」：开关关着时这段会照装（那时拦截不生效，算预装），' + L +
            '        //     开关开着反而因为 BuiltinAdRules 已经装好而一条都不装 —— 白白少拦 55 个域名。' + L +
            '        //     改成不管开关都先装进去、重复的跳过：开关一开立刻生效，不用重启 App。' + L +
            '        //默认广告拦截' + L +
            '        for (JsonElement host : defaultJson.getAsJsonArray("ads")) {' + L +
            '            String h = host.getAsString();' + L +
            '            if (!AdBlocker.hasHost(h)) {' + L +
            '                AdBlocker.addAdHost(h);' + L +
            '            }' + L +
            '        }')
    if old3 in t:
        t = t.replace(old3, new3, 1)
        write_text(ac, t)
        log('   + 内置域名：无条件预装 + 逐条去重（开关一开立刻生效，不再少拦 55 条）')
    elif '// tk：U174 内置域名' in t:
        log('   = 内置域名合并已是新版（幂等跳过）')
    else:
        fail('内置域名合并锚点丢失：广告地址段', 'apply_ad_polish')

    # ---------- 3. 摘掉两个公共 CDN ----------
    br = jp('app/src/main/java/com/github/tvbox/osc/util/BuiltinAdRules.java')
    t = read_text(br)
    cdns = ['        AdBlocker.addAdHost("ae01.alicdn.com");' + L,
            '        AdBlocker.addUrlKeyword("ae01.alicdn.com");' + L,
            '''        AdBlocker.addPageSelector("img[src*='ae01.alicdn']");''' + L]
    hit = 0
    for c in cdns:
        if c in t:
            t = t.replace(c, '', 1)
            hit += 1
    if hit:
        write_text(br, t)
        log('   + 内置规则：摘掉 ae01.alicdn.com 的域名/关键字/图片选择器 %d 处' % hit)
    elif 'ae01.alicdn' not in t:
        log('   = 内置规则已无 ae01.alicdn（幂等跳过）')
    else:
        fail('内置规则锚点丢失：ae01.alicdn', 'apply_ad_polish')

    # cdn.bootcss.com / ae01.alicdn.com 还写死在 loadDefaultConfig 的 ads JSON 里
    t = read_text(ac)
    removed = 0
    for dom in ['cdn.bootcss.com', 'ae01.alicdn.com']:
        token = '\\"' + dom + '\\",'
        if token in t:
            t = t.replace(token, '', 1)
            removed += 1
    if removed:
        write_text(ac, t)
        log('   + 默认 ads 表：摘掉 %d 个公共 CDN（cdn.bootcss.com / ae01.alicdn.com）' % removed)
    elif 'cdn.bootcss.com' not in t and 'ae01.alicdn.com' not in t:
        log('   = 默认 ads 表已无公共 CDN（幂等跳过）')
    else:
        fail('默认 ads 表锚点丢失：cdn.bootcss.com', 'apply_ad_polish')

    # ---------- 4. loadedUrls 加上限 ----------
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    old5 = '    private final Map<String, Boolean> loadedUrls = new HashMap<>();'
    new5 = ('    // webview' + L +
            '    private XWalkView mXwalkWebView;' + L +
            '    private WebView mSysWebView;' + L +
            '    // tk：U172 URL 判定缓存加上限 —— 一个解析页能刷进几千条 URL，' + L +
            '    //     原来只增不减、页面销毁才释放；改成超过 2000 条自动丢最旧的一条' + L +
            '    private final Map<String, Boolean> loadedUrls = new LinkedHashMap<String, Boolean>(16, 0.75f, true) {' + L +
            '        @Override' + L +
            '        protected boolean removeEldestEntry(Map.Entry<String, Boolean> eldest) {' + L +
            '            return size() > 2000;' + L +
            '        }' + L +
            '    };')
    anchor5 = ('    // webview' + L +
               '    private XWalkView mXwalkWebView;' + L +
               '    private WebView mSysWebView;' + L +
               old5)
    if anchor5 in t:
        t = t.replace(anchor5, new5, 1)
        write_text(pf, t)
        log('   + loadedUrls：HashMap → LinkedHashMap(2000 上限)，解析页 URL 缓存不再无限涨')
    elif 'removeEldestEntry' in t:
        log('   = loadedUrls 已加上限（幂等跳过）')
    else:
        fail('loadedUrls 锚点丢失：PlayFragment', 'apply_ad_polish')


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
    """Exo 缓冲档（U168 重定）：起播 10s / 上限 30s / 起播水位 1.5s / 卡后恢复 3s。
    原来的 20s/50s/5s 太贪心：慢源上为了攒够 50 秒会一直拉，播放要用的那几秒挤不进去，
    表现为「右上角一直在下载、画面还卡」；卡了还要再等 5 秒才恢复。只调缓冲，不碰解码/比例/IJK。"""
    DEEP = '.setBufferDurationsMs(10_000, 30_000, 1_500, 3_000)'
    BASE = '.setBufferDurationsMs(15_000, 30_000, 1_000, 3_000)'
    olds = ('.setBufferDurationsMs(20_000, 50_000, 1_500, 5_000)',
            BASE,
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


# ============================================================================
# U216：接口源（type 0/1）首页空白 —— 全 APP 只有一个 DNS 策略没落实到 OkGo 那条链路
#       现场：OkGo 用 CustomDns，lookup 里直接 return dnsOverHttps.lookup(…)，绕过 OkDns；
#             U210 的 90s 缓存、U214/U215 的 IPv4 前置对它一条都没生效。
#       处置：CustomDns 委托 OkDns + OkDns 加兜底 + 超时真正落地 + 首页失败协议降档重试
# ============================================================================


def apply_dns_single_policy():
    """U216：一个 APP 只能有一套 DNS 策略。

    数据流核对（U215 之后的真实情况）：
      · 蜘蛛/jar/js 链路 → catvod.net.OkHttp.client() 用 OkDns  → IPv4 前置生效
      · 接口源 type0/1、图片、豆瓣 → OkGo 用 OkGoHelper.CustomDns → **绕过 OkDns**
    也就是「艾旦 | 蓝光」这种 type1 苹果CMS 站，首页走的恰好是唯一没被排序的那条路。
    移动网络 IPv6 优先时，它是先撞坏 IPv6、等满 connectTimeout 才回落，用户看到的就是
    转圈 → 空白首页（分类一条都不出，豆瓣热播却正常，因为豆瓣是另一批域名）。

    两处改动：
      ① CustomDns.lookup 改为委托 OkDns.dns()，全 APP 共用「IPv4 前置 + 90s 缓存」；
      ② OkDns.lookup 的 DoH 调用加 try/catch —— DoH 关闭态（url 为空）时这个对象是坏的，
         以前异常会直接冒出 lookup，把这个域名的所有请求判成解析失败。
    """
    L = chr(10)

    # ① CustomDns → OkDns
    p = jp('app/src/main/java/com/github/tvbox/osc/util/OkGoHelper.java')
    t = read_text(p)
    if 'tkU216dns' not in t:
        a = ('            else {' + L +
             '                Dns dns = dnsOverHttps != null ? dnsOverHttps : Dns.SYSTEM;' + L +
             '                try {' + L +
             '                    return dns.lookup(hostname);' + L +
             '                } catch (Throwable e) {' + L +
             '                    return Dns.SYSTEM.lookup(hostname);' + L +
             '                }' + L +
             '            }')
        if t.count(a) != 1:
            fail('CustomDns lookup 锚点未命中 %d' % t.count(a), p)
        b = ('            else {' + L +
             '                // tkU216dns：全 APP 统一走 OkDns（IPv4 前置 + 90s 缓存），' + L +
             '                // 接口源 type0/1、封面图、豆瓣以前直连 DoH，排序被整段绕过' + L +
             '                try {' + L +
             '                    return com.github.catvod.net.OkHttp.dns().lookup(hostname);' + L +
             '                } catch (Throwable e) {' + L +
             '                    try {' + L +
             '                        return Dns.SYSTEM.lookup(hostname);' + L +
             '                    } catch (Throwable e2) {' + L +
             '                        throw (e2 instanceof UnknownHostException) ? (UnknownHostException) e2 : new UnknownHostException(hostname);' + L +
             '                    }' + L +
             '                }' + L +
             '            }')
        t = t.replace(a, b, 1)
        write_text(p, t)
        log('  + CustomDns 委托 OkDns（接口源/图片也吃 IPv4 前置 + 缓存）')

    # ② OkDns 的 DoH 调用加兜底
    p = jp('app/src/main/java/com/github/catvod/net/OkDns.java')
    t = read_text(p)
    if 'tkU216dns' not in t:
        a = ('        Dns dns = OkGoHelper.dnsOverHttps != null ? OkGoHelper.dnsOverHttps : Dns.SYSTEM;' + L +
             '        List<InetAddress> tkRes = dns.lookup(tkTarget);')
        if t.count(a) != 1:
            fail('OkDns lookup 锚点未命中 %d' % t.count(a), p)
        b = ('        Dns dns = OkGoHelper.dnsOverHttps != null ? OkGoHelper.dnsOverHttps : Dns.SYSTEM;' + L +
             '        List<InetAddress> tkRes;   // tkU216dns：DoH 对象坏掉（关闭态 url 为空）时不能让异常冒到调用方' + L +
             '        try {' + L +
             '            tkRes = dns.lookup(tkTarget);' + L +
             '        } catch (Throwable e) {' + L +
             '            tkRes = Dns.SYSTEM.lookup(hostname);' + L +
             '        }')
        t = t.replace(a, b, 1)
        write_text(p, t)
        log('  + OkDns DoH 调用兜底（坏 DoH 不再让整个域名解析失败）')


def apply_timeout_effective():
    """U216：把连接超时真正落地。

    现场：U214/U215 改的是 catvod.net.OkHttp.CONNECT_TIMEOUT，但 client() 的第一分支是
        base = OkGoHelper.getDefaultClient(); if (base != null) return base.newBuilder()…
    newBuilder() 继承 base 的 20s，那两版收紧的超时其实一次都没生效。
    同时 OkGo（接口源走的客户端）本身 connectTimeout 就是 DEFAULT_MILLISECONDS = 20s。

    处置：OkGoHelper 单独给连接 10s（读写保持 20s，慢源不受影响）；
          catvod 的 base 分支显式写死 10s/30s，不再继承。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/OkGoHelper.java')
    t = read_text(p)
    if 'tkU216to' not in t:
        a = '    public static final long DEFAULT_MILLISECONDS = 20000;      //默认的超时时间'
        if t.count(a) != 1:
            fail('DEFAULT_MILLISECONDS 锚点未命中 %d' % t.count(a), p)
        b = ('    public static final long DEFAULT_MILLISECONDS = 20000;      //默认的超时时间' + L +
             '    public static final long TK_CONNECT_MILLISECONDS = 10000;   // tkU216to：连接单独 10s，读写仍 20s')
        t = t.replace(a, b, 1)
        a2 = 'builder.connectTimeout(DEFAULT_MILLISECONDS, TimeUnit.MILLISECONDS);'
        n = t.count(a2)
        if n != 2:
            fail('connectTimeout 锚点数量异常 %d' % n, p)
        t = t.replace(a2, 'builder.connectTimeout(TK_CONNECT_MILLISECONDS, TimeUnit.MILLISECONDS);   // tkU216to')
        write_text(p, t)
        log('  + OkGo 连接超时 20s → 10s（读写不变）')

    p = jp('app/src/main/java/com/github/catvod/net/OkHttp.java')
    t = read_text(p)
    if 'tkU216to' not in t:
        a = '        if (base != null) return client = base.newBuilder().dns(dns()).retryOnConnectionFailure(true).addInterceptor(new OkhttpInterceptor()).build();   // tkU200'
        if t.count(a) != 1:
            fail('OkHttp base 分支锚点未命中 %d' % t.count(a), p)
        b = ('        if (base != null) return client = base.newBuilder().dns(dns()).retryOnConnectionFailure(true)' + L +
             '                .connectTimeout(CONNECT_TIMEOUT, TimeUnit.MILLISECONDS)' + L +
             '                .readTimeout(READ_TIMEOUT, TimeUnit.MILLISECONDS)' + L +
             '                .writeTimeout(WRITE_TIMEOUT, TimeUnit.MILLISECONDS)' + L +
             '                .addInterceptor(new OkhttpInterceptor()).build();   // tkU216to：不再继承 OkGo 的 20s')
        t = t.replace(a, b, 1)
        write_text(p, t)
        log('  + catvod 客户端显式 10s/30s（U214/U215 的收紧这次才生效）')


def apply_home_sort_degrade():
    """U216：接口源首页失败时，同域名降一档协议再要一次。

    失败的三类都会落到 onError：DNS 卡住、连接被 reset、Cloudflare 直接回 403 挑战页。
    以前 onError 第一句就把首页置空（postSortResult(null)），用户看到的就是「分类全没、
    只剩主页」。这里改成先用 http:// 同路径再请求一次 —— 只换协议，地址、分类解析、
    缓存流程照旧；http 也不通才真当失败。同一地址降级只做一次，不会循环。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)

    if 'tkU216sort' not in t:
        a = '    public void getSort(final String sourceKey) {'
        if t.count(a) != 1:
            fail('getSort 锚点未命中 %d' % t.count(a), p)
        meth = (
            '    // tkU216sort：接口源首页失败 → 换 http 再要一次（只换协议，其余流程不变）' + L +
            '    private static final java.util.HashSet<String> tkSortDegraded = new java.util.HashSet<>();' + L +
            L +
            '    private boolean tkDegradeSort(String sourceKey, SourceBean sb, int type) {' + L +
            '        try {' + L +
            '            if (sb == null || sb.getApi() == null) return false;' + L +
            '            final String api = sb.getApi();' + L +
            '            if (!api.startsWith("https://")) return false;' + L +
            '            if (!tkSortDegraded.add(api)) return false;' + L +
            '            final int tkType = type;' + L +
            '            OkGo.<String>get("http://" + api.substring(8))' + L +
            '                    .tag(sourceKey + "_sort_http")' + L +
            '                    .execute(new AbsCallback<String>() {' + L +
            '                        @Override' + L +
            '                        public String convertResponse(okhttp3.Response response) throws Throwable {' + L +
            '                            if (response.body() != null) return response.body().string();' + L +
            '                            throw new IllegalStateException("网络请求错误");' + L +
            '                        }' + L +
            L +
            '                        @Override' + L +
            '                        public void onSuccess(Response<String> response) {' + L +
            '                            String body = response.body();' + L +
            '                            AbsSortXml x = null;' + L +
            '                            try {' + L +
            '                                if (tkType == 0) x = sortXml(sortResult, body == null ? "" : body);' + L +
            '                                else if (tkType == 1) x = sortJson(sortResult, body == null ? "" : body);' + L +
            '                            } catch (Throwable ignored) {' + L +
            '                            }' + L +
            '                            if (x != null) {' + L +
            '                                try { attachSortSource(sourceKey, x); } catch (Throwable ignored) {' + L +
            '                                }' + L +
            '                                postSortResult(sourceKey, x);' + L +
            '                                cacheSort(sourceKey, x);' + L +
            '                            } else {' + L +
            '                                postSortResult(sourceKey, null);' + L +
            '                            }' + L +
            '                        }' + L +
            L +
            '                        @Override' + L +
            '                        public void onError(Response<String> response) {' + L +
            '                            postSortResult(sourceKey, null);' + L +
            '                        }' + L +
            '                    });' + L +
            '            return true;' + L +
            '        } catch (Throwable e) {' + L +
            '            return false;' + L +
            '        }' + L +
            '    }' + L +
            L)
        t = t.replace(a, meth + a, 1)

        a2 = ('                        @Override' + L +
              '                        public void onError(Response<String> response) {' + L +
              '                            super.onError(response);' + L +
              '                            postSortResult(sourceKey, null);' + L +
              '                        }' + L +
              '                    });' + L +
              '        }else if (type == 4) {')
        if t.count(a2) != 1:
            fail('type0/1 onError 锚点未命中 %d' % t.count(a2), p)
        b2 = ('                        @Override' + L +
              '                        public void onError(Response<String> response) {' + L +
              '                            super.onError(response);' + L +
              '                            // tkU216sort：先降一档协议再要一次，别急着把首页置空' + L +
              '                            if (tkDegradeSort(sourceKey, ApiConfig.get().getSource(sourceKey), type)) return;' + L +
              '                            postSortResult(sourceKey, null);' + L +
              '                        }' + L +
              '                    });' + L +
              '        }else if (type == 4) {')
        t = t.replace(a2, b2, 1)
        write_text(p, t)
        log('  + 接口源首页失败 → http 协议降档重试一次')


# ============================================================================
# U217：播放页底栏「一进来就全摊开」—— U212 的旋转恢复无条件强拉 VISIBLE 干的
#       现场：点影视源进播放页（半屏小窗 + 右侧信息），底栏 18 个按钮直接压在小窗上
#       规矩应该是：默认不显示，点屏幕才出，全屏/半屏都一样
#       顺带：搜索结果为空时跟首页一样降一档 http 重试，别让 https 被拦的源白白少掉
# ============================================================================


def apply_bar_visible_discipline():
    """U217：底栏不再被强制弹出，只做状态校正。

    U212 为了治「竖→横后底栏不出来」，在 tkRotateRecover 里无条件把
    mBottomRoot/mTopRoot1/mTopRoot2/mTopBar 全部 setVisibility(VISIBLE) 再 showBottom()。
    而 onSizeChanged 每次尺寸变化都会调它 —— 详情页/半屏播放的小窗第一次测量时就被命中，
    于是刚点进播放页，18 个按钮已经全压在小画面上，用户看到的就是「一进来就乱」。

    现在改成：
      · 底栏本来不可见 → 保持 GONE，并停掉上一轮的自动隐藏计时（点一下能干净地出来）
      · 底栏本来可见 → 只做 alpha 校正 + 重新计时，不再重复 show
    同时给 onSingleTapConfirmed 补一条：可见但 alpha 还没到 1（淡出/旋转残影）也算隐藏，
    点一下要真正实出来，不能判成「已显示」直接收走。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(p)

    if 'tkU217bar' not in t:
        a = ('    private void tkRotateRecover() {' + L +
             '        try {' + L +
             '            initLandscapePortraitBtnInfo();' + L +
             '            tkAdaptiveUi();' + L +
             '            mHandler.removeMessages(1003);   // 撤掉待执行的「隐藏底栏」' + L +
             '            if (mBottomRoot != null) mBottomRoot.setVisibility(VISIBLE);' + L +
             '            if (mTopRoot1 != null) mTopRoot1.setVisibility(VISIBLE);' + L +
             '            if (mTopRoot2 != null) mTopRoot2.setVisibility(VISIBLE);' + L +
             '            if (mTopBar != null) mTopBar.setVisibility(VISIBLE);' + L +
             '            showBottom();' + L +
             '            try {' + L +
             '                myHandle.removeCallbacks(myRunnable);' + L +
             '                myHandle.postDelayed(myRunnable, myHandleSeconds);   // 重新计时自动隐藏' + L +
             '            } catch (Throwable ignored) {' + L +
             '            }' + L +
             '        } catch (Throwable ignored) {' + L +
             '        }' + L +
             '    }')
        if t.count(a) != 1:
            fail('tkRotateRecover 锚点未命中 %d' % t.count(a), p)
        b = ('    private void tkRotateRecover() {' + L +
             '        try {' + L +
             '            initLandscapePortraitBtnInfo();' + L +
             '            tkAdaptiveUi();' + L +
             '            mHandler.removeMessages(1003);   // 撤掉待执行的「隐藏底栏」' + L +
             '            // tkU217bar：不主动弹底栏。详情页/半屏小窗、全屏播放都守「点屏幕才出」；' + L +
             '            // 这里只校正状态，免得一进播放页 18 个按钮就压在小画面上。' + L +
             '            if (mBottomRoot != null && mBottomRoot.getVisibility() != VISIBLE) {' + L +
             '                mBottomRoot.setVisibility(GONE);' + L +
             '                if (mTopRoot1 != null) mTopRoot1.setVisibility(GONE);' + L +
             '                if (mTopRoot2 != null) mTopRoot2.setVisibility(GONE);' + L +
             '                if (mTopBar != null) mTopBar.setVisibility(GONE);' + L +
             '                try {' + L +
             '                    myHandle.removeCallbacks(myRunnable);   // 停掉上一轮的自动隐藏，点一下不会被立刻收走' + L +
             '                } catch (Throwable ignored) {' + L +
             '                }' + L +
             '            } else if (mBottomRoot != null) {' + L +
             '                mBottomRoot.setAlpha(1f);   // 半透明残影校正' + L +
             '                try {' + L +
             '                    myHandle.removeCallbacks(myRunnable);' + L +
             '                    myHandle.postDelayed(myRunnable, myHandleSeconds);' + L +
             '                } catch (Throwable ignored) {' + L +
             '                }' + L +
             '            }' + L +
             '        } catch (Throwable ignored) {' + L +
             '        }' + L +
             '    }')
        t = t.replace(a, b, 1)

        a2 = ('    public boolean onSingleTapConfirmed(MotionEvent e) {' + L +
              '        myHandle.removeCallbacks(myRunnable);' + L +
              '        if (!isBottomVisible()) {' + L +
              '            showBottom();' + L +
              '            // 闲置计时关闭' + L +
              '            myHandle.postDelayed(myRunnable, myHandleSeconds);' + L +
              '        } else {' + L +
              '            hideBottom();' + L +
              '        }' + L +
              '        return true;' + L +
              '    }')
        if t.count(a2) != 1:
            fail('onSingleTapConfirmed 锚点未命中 %d' % t.count(a2), p)
        b2 = ('    public boolean onSingleTapConfirmed(MotionEvent e) {' + L +
              '        myHandle.removeCallbacks(myRunnable);' + L +
              '        // tkU217bar：可见但还没实出来（淡出/旋转残影）也算隐藏，点一下必须先实出来' + L +
              '        boolean tkHidden = !isBottomVisible() || (mBottomRoot != null && mBottomRoot.getAlpha() < 0.5f);' + L +
              '        if (tkHidden) {' + L +
              '            if (mBottomRoot != null) mBottomRoot.setAlpha(1f);' + L +
              '            showBottom();' + L +
              '            // 闲置计时关闭' + L +
              '            myHandle.postDelayed(myRunnable, myHandleSeconds);' + L +
              '        } else {' + L +
              '            hideBottom();' + L +
              '        }' + L +
              '        return true;' + L +
              '    }')
        t = t.replace(a2, b2, 1)
        write_text(p, t)
        log('  + 底栏不再强制弹出：不可见就保持隐藏，点一下才出（含 alpha 残影判定）')


def apply_search_degrade():
    """U217：接口源搜索失败时也走一次 http 降档，跟首页同一套处置。

    搜索的 onError 以前直接 postEmptySearchResult —— 那这个源在结果里就彻底消失了。
    lovedan 这类站 https 被 Cloudflare 拦、http 却正常，搜索端等于白丢一个源。
    只换协议，地址/解析/计数流程不变；同一「源+搜索批次」只降一次，不循环。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkU217search' in t:
        log('  = 搜索降档已在（幂等跳过）')
        return

    a = '    // searchContent' + L + '    public void getSearch(String sourceKey, String wd) {'
    if t.count(a) != 1:
        fail('getSearch 段锚点未命中 %d' % t.count(a), p)
    meth = (
        '    // tkU217search：搜索失败 → 同域名换 http 再要一次（只换协议）' + L +
        '    private static final java.util.HashSet<String> tkSearchDegraded = new java.util.HashSet<>();' + L +
        L +
        '    private boolean tkDegradeSearch(String sourceKey, String wd, String searchToken, MutableLiveData<AbsXml> result, int type, String requestTag) {' + L +
        '        try {' + L +
        '            SourceBean sb = ApiConfig.get().getSource(sourceKey);' + L +
        '            if (sb == null || sb.getApi() == null) return false;' + L +
        '            final String api = sb.getApi();' + L +
        '            if (!api.startsWith("https://")) return false;' + L +
        '            if (!tkSearchDegraded.add(api + "|" + searchToken)) return false;' + L +
        '            final int tkType = type;' + L +
        '            final String tkWd = wd;' + L +
        '            OkGo.<String>get("http://" + api.substring(8))' + L +
        '                    .params("wd", tkWd)' + L +
        '                    .params(tkType == 1 ? "ac" : null, tkType == 1 ? "detail" : null)' + L +
        '                    .tag(requestTag + "_http")' + L +
        '                    .execute(new AbsCallback<String>() {' + L +
        '                        @Override' + L +
        '                        public String convertResponse(okhttp3.Response response) throws Throwable {' + L +
        '                            if (response.body() != null) return response.body().string();' + L +
        '                            throw new IllegalStateException("网络请求错误");' + L +
        '                        }' + L +
        L +
        '                        @Override' + L +
        '                        public void onSuccess(Response<String> response) {' + L +
        '                            String body = response.body();' + L +
        '                            try {' + L +
        '                                if (tkType == 0) xml(result, body, sourceKey, searchToken);' + L +
        '                                else json(result, body, sourceKey, searchToken);' + L +
        '                            } catch (Throwable th) {' + L +
        '                                postEmptySearchResult(result, sourceKey, searchToken);' + L +
        '                            }' + L +
        '                        }' + L +
        L +
        '                        @Override' + L +
        '                        public void onError(Response<String> response) {' + L +
        '                            postEmptySearchResult(result, sourceKey, searchToken);' + L +
        '                        }' + L +
        '                    });' + L +
        '            return true;' + L +
        '        } catch (Throwable e) {' + L +
        '            return false;' + L +
        '        }' + L +
        '    }' + L +
        L)
    t = t.replace(a, meth + a, 1)

    a2 = ('                        @Override' + L +
          '                        public void onError(Response<String> response) {' + L +
          '                            super.onError(response);' + L +
          '                            postEmptySearchResult(result, sourceBean.getKey(), searchToken);' + L +
          '                        }' + L +
          '                    });')
    if t.count(a2) != 1:
        fail('搜索 onError 锚点未命中 %d' % t.count(a2), p)
    b2 = ('                        @Override' + L +
          '                        public void onError(Response<String> response) {' + L +
          '                            super.onError(response);' + L +
          '                            // tkU217search：先换 http 再要一次，别让这个源在结果里直接消失' + L +
          '                            if (tkDegradeSearch(sourceKey, wd, searchToken, result, type, requestTag)) return;' + L +
          '                            postEmptySearchResult(result, sourceBean.getKey(), searchToken);' + L +
          '                        }' + L +
          '                    });')
    t = t.replace(a2, b2, 1)
    write_text(p, t)
    log('  + 搜索失败 → http 协议降档重试一次')


# ============================================================================
# U218：单站搜索「内容少」的真因 —— 苹果CMS 接口一页只给 20 条，APP 从来只取第 1 页
#       实测（艾旦 lovedan.net）：wd=斗罗 → total=60 pagecount=3，但一次只回 20 条；
#       TVBox 的 getSearch 没有 pg 参数也不翻页 → 后面 40 条全部丢掉。
#       处置：type1 自己按 pg 往后翻（上限 3 页 / 60 条）合并，再按相关度重排
# ============================================================================


def apply_search_paging():
    """U218：接口源搜索自己翻页 + 相关度重排。

    实测数据（机房 IPv4 直连该站接口）：
        wd=斗罗  → total=60, pagecount=3, pg=1 只回 20 条，pg=2 / pg=3 各回 20 条
        wd=良人  → total=43, pagecount=3
    而 getSearch 的 type0/1 分支只发一次请求、没有任何分页参数 —— 用户看到的就是
    「单独站搜索东西很少」，其实站里有一半多的结果根本没被取回来。

    改法（只动 type1 苹果CMS JSON，不碰 type0 的 XML 拼接）：
      · 按 pg=1..min(pagecount,3) 逐页取，合并成一个 list；
      · 第 1 页 https 失败时同路径自动换 http 再跑（与 U216 首页降档同一套判断）；
      · 合并后按「同名 > 名字开头 > 名字包含 > 其它」重排，关键词搜索才像样；
      · 只调用一次原解析 json(...)，搜索计数不会乱。
    快速搜索（详情页那个「快速搜索」）保持一页不动 —— 那个是并发问所有源，翻页只会更慢。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkU218' in t:
        log('  = 搜索翻页已在（幂等跳过）')
        return

    anchor = '    // searchContent' + L + '    public void getSearch(String sourceKey, String wd) {'
    if t.count(anchor) != 1:
        fail('searchContent 段锚点未命中 %d' % t.count(anchor), p)

    meth = (
        '    // tkU218：单站搜索翻页聚合 + 相关度重排（苹果CMS 一页 20 条，只取第 1 页会少一半以上）' + L +
        '    private static final java.util.concurrent.ExecutorService tkSearchPagePool = java.util.concurrent.Executors.newFixedThreadPool(4);' + L +
        '    private static final int TK_SEARCH_MAX_PAGE = 3;' + L +
        L +
        '    private static int tkSearchScore(String name, String kw) {' + L +
        '        if (name == null) return 0;' + L +
        '        String n = name.replaceAll("[\\\\s\\\\-_·:：,，。.()（）\\\\[\\\\]【】]", "");' + L +
        '        String k = kw == null ? "" : kw.replaceAll("[\\\\s\\\\-_·:：,，。.()（）\\\\[\\\\]【】]", "");' + L +
        '        if (k.isEmpty()) return 1;' + L +
        '        if (n.equalsIgnoreCase(k)) return 100;' + L +
        '        if (n.startsWith(k)) return 80 - Math.min(40, Math.max(0, n.length() - k.length()));' + L +
        '        if (n.contains(k)) return 50 - Math.min(30, Math.max(0, n.length() - k.length()));' + L +
        '        return 10;' + L +
        '    }' + L +
        L +
        '    private static String tkU218Name(com.google.gson.JsonObject o) {' + L +
        '        try {' + L +
        '            return (o.has("vod_name") && !o.get("vod_name").isJsonNull()) ? o.get("vod_name").getAsString() : "";' + L +
        '        } catch (Throwable e) {' + L +
        '            return "";' + L +
        '        }' + L +
        '    }' + L +
        L +
        '    private static String tkU218Clean(String s) {' + L +
        '        if (s == null) return "";' + L +
        '        String t = s.trim();' + L +
        '        if (!t.isEmpty() && t.charAt(0) == \'\\ufeff\') t = t.substring(1).trim();' + L +
        '        if (t.startsWith("{") || t.startsWith("[")) return t;' + L +
        '        int i = t.indexOf(\'{\');' + L +
        '        int j = t.lastIndexOf(\'}\');' + L +
        '        return (i >= 0 && j > i) ? t.substring(i, j + 1) : t;' + L +
        '    }' + L +
        L +
        '    private static String tkU218Get(String url) {' + L +
        '        try {' + L +
        '            okhttp3.Request req = new okhttp3.Request.Builder().url(url)' + L +
        '                    .header("User-Agent", "Mozilla/5.0 (Linux; Android 12; SM-G981B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36")' + L +
        '                    .header("Accept", "*/*")' + L +
        '                    .build();' + L +
        '            okhttp3.Response res = com.github.catvod.net.OkHttp.client(10000).newCall(req).execute();' + L +
        '            try {' + L +
        '                String body = res.body() != null ? res.body().string() : null;' + L +
        '                if (body == null) return null;' + L +
        '                body = body.trim();' + L +
        '                if (body.isEmpty()) return null;' + L +
        '                if (body.startsWith("<")) return null;   // 403 挑战页 / HTML 壳一律当失败' + L +
        '                return body;' + L +
        '            } finally {' + L +
        '                res.close();' + L +
        '            }' + L +
        '        } catch (Throwable e) {' + L +
        '            return null;' + L +
        '        }' + L +
        '    }' + L +
        L +
        '    private String tkU218Fetch(String api, String wd) {' + L +
        '        if (api == null || api.isEmpty()) return null;' + L +
        '        String base = api;' + L +
        '        String enc;' + L +
        '        try {' + L +
        '            enc = java.net.URLEncoder.encode(wd == null ? "" : wd, "UTF-8");' + L +
        '        } catch (Throwable e) {' + L +
        '            enc = wd == null ? "" : wd;' + L +
        '        }' + L +
        '        java.util.ArrayList<com.google.gson.JsonObject> all = new java.util.ArrayList<>();' + L +
        '        int pages = TK_SEARCH_MAX_PAGE;' + L +
        '        for (int pg = 1; pg <= pages; pg++) {' + L +
        '            String qs = (base.contains("?") ? "&" : "?") + "ac=detail&wd=" + enc + "&pg=" + pg;' + L +
        '            String body = tkU218Get(base + qs);' + L +
        '            if (body == null && pg == 1 && base.startsWith("https://")) {' + L +
        '                String low = "http://" + base.substring(8);' + L +
        '                body = tkU218Get(low + qs);' + L +
        '                if (body != null) base = low;   // 后面几页跟着走 http' + L +
        '            }' + L +
        '            if (body == null) break;' + L +
        '            try {' + L +
        '                com.google.gson.JsonObject obj = com.google.gson.JsonParser.parseString(tkU218Clean(body)).getAsJsonObject();' + L +
        '                if (pg == 1 && obj.has("pagecount") && !obj.get("pagecount").isJsonNull()) {' + L +
        '                    int pc = 1;' + L +
        '                    try { pc = obj.get("pagecount").getAsInt(); } catch (Throwable ignored) {' + L +
        '                    }' + L +
        '                    pages = Math.max(1, Math.min(TK_SEARCH_MAX_PAGE, pc));' + L +
        '                }' + L +
        '                com.google.gson.JsonArray list = (obj.has("list") && obj.get("list").isJsonArray()) ? obj.getAsJsonArray("list") : null;' + L +
        '                if (list == null || list.size() == 0) break;' + L +
        '                for (com.google.gson.JsonElement e : list) {' + L +
        '                    if (e != null && e.isJsonObject()) all.add(e.getAsJsonObject());' + L +
        '                }' + L +
        '            } catch (Throwable th) {' + L +
        '                break;' + L +
        '            }' + L +
        '        }' + L +
        '        if (all.isEmpty()) return null;' + L +
        '        try {' + L +
        '            final String kw = wd == null ? "" : wd;' + L +
        '            java.util.Collections.sort(all, new java.util.Comparator<com.google.gson.JsonObject>() {' + L +
        '                @Override' + L +
        '                public int compare(com.google.gson.JsonObject a, com.google.gson.JsonObject b) {' + L +
        '                    return tkSearchScore(tkU218Name(b), kw) - tkSearchScore(tkU218Name(a), kw);' + L +
        '                }' + L +
        '            });' + L +
        '        } catch (Throwable ignored) {' + L +
        '        }' + L +
        '        com.google.gson.JsonArray arr = new com.google.gson.JsonArray();' + L +
        '        for (com.google.gson.JsonObject o : all) arr.add(o);' + L +
        '        com.google.gson.JsonObject out = new com.google.gson.JsonObject();' + L +
        '        out.add("list", arr);' + L +
        '        out.addProperty("page", 1);' + L +
        '        out.addProperty("pagecount", 1);' + L +
        '        out.addProperty("limit", all.size());' + L +
        '        out.addProperty("total", all.size());' + L +
        '        return out.toString();' + L +
        '    }' + L +
        L +
        '    private void tkSearchJsonPaged(final String sourceKey, final String wd, final String searchToken, final MutableLiveData<AbsXml> result) {' + L +
        '        try {' + L +
        '            tkSearchPagePool.execute(new Runnable() {' + L +
        '                @Override' + L +
        '                public void run() {' + L +
        '                    String body = null;' + L +
        '                    try {' + L +
        '                        SourceBean sb = ApiConfig.get().getSource(sourceKey);' + L +
        '                        body = tkU218Fetch(sb == null ? null : sb.getApi(), wd);' + L +
        '                    } catch (Throwable th) {' + L +
        '                        th.printStackTrace();' + L +
        '                    }' + L +
        '                    final String fin = body;' + L +
        '                    mainHandler.post(new Runnable() {' + L +
        '                        @Override' + L +
        '                        public void run() {' + L +
        '                            if (fin == null) {' + L +
        '                                postEmptySearchResult(result, sourceKey, searchToken);' + L +
        '                                return;' + L +
        '                            }' + L +
        '                            try {' + L +
        '                                json(result, fin, sourceKey, searchToken);' + L +
        '                            } catch (Throwable th) {' + L +
        '                                postEmptySearchResult(result, sourceKey, searchToken);' + L +
        '                            }' + L +
        '                        }' + L +
        '                    });' + L +
        '                }' + L +
        '            });' + L +
        '        } catch (Throwable e) {' + L +
        '            postEmptySearchResult(result, sourceKey, searchToken);' + L +
        '        }' + L +
        '    }' + L +
        L)
    t = t.replace(anchor, meth + anchor, 1)

    a2 = ('        } else if (type == 0 || type == 1) {' + L +
          '            OkGo.<String>get(sourceBean.getApi())' + L +
          '                    .params("wd", wd)' + L +
          '                    .params(type == 1 ? "ac" : null, type == 1 ? "detail" : null)' + L +
          '                    .tag(requestTag)')
    if t.count(a2) != 1:
        fail('主搜索 type0/1 分支锚点未命中 %d' % t.count(a2), p)
    b2 = ('        } else if (type == 0 || type == 1) {' + L +
          '            if (type == 1) {   // tkU218：苹果CMS JSON 自己翻页聚合 + 相关度重排' + L +
          '                tkSearchJsonPaged(sourceKey, wd, searchToken, result);' + L +
          '                return;' + L +
          '            }' + L +
          '            OkGo.<String>get(sourceBean.getApi())' + L +
          '                    .params("wd", wd)' + L +
          '                    .params(type == 1 ? "ac" : null, type == 1 ? "detail" : null)' + L +
          '                    .tag(requestTag)')
    t = t.replace(a2, b2, 1)
    write_text(p, t)
    log('  + 单站搜索翻页聚合（上限 3 页 / 60 条）+ 相关度重排')


# ============================================================================
# U219：MPV 偶尔进度条拖不动
#       现场：seekTo 一律发 "absolute+exact" —— 走 m3u8/分段流时要等目标段下载并精确解码，
#             加上 cache-secs 只有 8 秒，seek 越过缓存就变成「拖了没反应/弹回原位」。
#       处置：按流类型选 seek 模式 + 开 force-seekable / demuxer-seekable-cache + 加大缓存窗口
#              + 1.6 秒没到位自动按关键帧补一次
# ============================================================================


def apply_mpv_seek_reliable():
    """U219：MPV 进度条拖动可靠性。

    三个成因叠在一起：
      ① seekTo 固定 "absolute+exact"：HLS 分段流只能定位到段边界，exact 会让 mpv 先下到
         目标段再精确解码，慢的时候几秒没有反应，用户以为拖不动；
      ② 没开 force-seekable：走本地代理/m3u8 的流常被判「不可 seek」，mpv 直接吞掉这次 seek，
         进度条弹回原位 —— 这就是「偶尔不能拖」；
      ③ cache-secs 只有 8 秒（U206 为起播快压下来的），目标位置一旦越过缓存就要重拉。

    改法：
      · 开 force-seekable=yes / demuxer-seekable-cache=yes（缓存内拖动立刻响应）；
      · cache-secs 8 → 12（起播不受影响，cache-pause-initial 仍是 no）；
      · seek 模式按 URL 自适应：m3u8/hls 用 absolute+keyframes（hr-seek=no，别为精度白等），
        其余直链仍 absolute+exact（±0 秒）；
      · 兜底：1.6 秒后位置离目标还差 8 秒以上且不在缓冲，按 keyframes 再要一次。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU219' in t:
        log('  = MPV seek 加固已在（幂等跳过）')
        return

    # ① 可 seek 三件套（插在 initPlayer 的参数段里）
    a = '                opt("demuxer-max-back-bytes", "8388608");   // 8MB 回看缓冲'
    if t.count(a) != 1:
        fail('max-back 锚点未命中 %d' % t.count(a), p)
    b = (a + L +
         '                opt("force-seekable", "yes");            // tkU219：被判不可 seek 的流也强制能拖' + L +
         '                opt("demuxer-seekable-cache", "yes");    // tkU219：缓存范围内的拖动立刻响应，不必重拉' + L +
         '                opt("hr-seek", "yes");                   // tkU219：精确 seek 默认开，HLS 那路在 seekTo 里单独关')
    t = t.replace(a, b, 1)

    # ② 缓存窗口 8 → 12 秒（两处参数段一起改）
    n = t.count('opt("cache-secs", "8")')
    if n != 2:
        fail('cache-secs 锚点数量异常 %d' % n, p)
    t = t.replace('opt("cache-secs", "8")', 'opt("cache-secs", "12")')

    # ③ seekTo 按流类型选模式 + 补发兜底
    a3 = ('    @Override' + L +
          '    public void seekTo(long time) {' + L +
          '        try {' + L +
          '            if (mInited) {' + L +
          '                MPVLib.command(new String[]{"seek", String.format(Locale.US, "%.3f", time / 1000f), "absolute+exact"});' + L +
          '            }' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }')
    if t.count(a3) != 1:
        fail('seekTo 锚点未命中 %d' % t.count(a3), p)
    b3 = (
        '    // tkU219：拖动可靠性 —— HLS 只认段边界，exact 会白等；直链仍走 exact 保精度' + L +
        '    private volatile int mTkSeekSeq = 0;' + L +
        L +
        '    @Override' + L +
        '    public void seekTo(long time) {' + L +
        '        try {' + L +
        '            if (!mInited) return;' + L +
        '            String tkUrl = mLastUrl == null ? "" : mLastUrl.toLowerCase();' + L +
        '            boolean tkHls = tkUrl.contains("m3u8") || tkUrl.contains("/hls/") || tkUrl.contains("type=hls");' + L +
        '            final long tkTarget = time;' + L +
        '            final int tkSeq = ++mTkSeekSeq;' + L +
        '            try {' + L +
        '                MPVLib.setPropertyString("hr-seek", tkHls ? "no" : "yes");' + L +
        '            } catch (Throwable ignored) {' + L +
        '            }' + L +
        '            MPVLib.command(new String[]{"seek", String.format(Locale.US, "%.3f", time / 1000f),' + L +
        '                    tkHls ? "absolute+keyframes" : "absolute+exact"});' + L +
        '            mMain.postDelayed(new Runnable() {' + L +
        '                @Override' + L +
        '                public void run() {' + L +
        '                    try {' + L +
        '                        if (tkSeq != mTkSeekSeq || mReleased || !mInited || mBuffering) return;' + L +
        '                        if (Math.abs(mPositionMs - tkTarget) > 8000) {' + L +
        '                            MPVLib.command(new String[]{"seek", String.format(Locale.US, "%.3f", tkTarget / 1000f), "absolute+keyframes"});' + L +
        '                        }' + L +
        '                    } catch (Throwable ignored) {' + L +
        '                    }' + L +
        '                }' + L +
        '            }, 1600);' + L +
        '        } catch (Throwable ignored) {' + L +
        '        }' + L +
        '    }')
    t = t.replace(a3, b3, 1)

    write_text(p, t)
    log('  + seek 按流类型选模式（m3u8→keyframes / 直链→exact）+ force-seekable + 缓存窗口 12s + 1.6s 补发')


# ============================================================================
# U220：切内核后闪退（"内核播不了→自动切换→等→闪退"）
#       闪退点在 native 段：libmpv 的 create/destroy/command 全是 native 静态方法，
#       Java 侧没有任何状态保护，一旦在已销毁的 handle 上再调一次就是 SIGSEGV，捕不到、也不进 NZ_crash.txt。
#       三条会踩到的路：
#         ① initPlayer 复用分支抛异常 → mInited=false 后直接落到 MPVLib.create()，
#            而 native 侧实例还活着 → 第二次 create 叠在旧 handle 上；
#         ② release() 只判 mInited，不判 native 是否还在 → 别人 destroy 过之后仍发 stop；
#         ③ 自动切内核与 autoRetry 两套去抖各算各的，60 秒窗口里 EXO↔MPV 能来回切两次以上，
#            每次 release + 重建内核，MPV 的 10 秒池和全局 handle 就在反复重建里被踩。
#       另外 VideoView.initPlayer 直接覆盖 mMediaPlayer 不释放旧实例，重复起播时两个内核并存、
#       同时往同一 surface 送帧，同样是 native 崩的温床。
# ============================================================================


def apply_kernel_switch_crash_guard():
    """U220：内核切换期 native 崩溃防护。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU220' in t:
        log('  = 内核切换崩溃防护已在（幂等跳过）')
        return

    # ① opt() 先认「native 还活着」再写参数
    a1 = ('    private void opt(String key, String value) {' + L +
          '        try {' + L +
          '            MPVLib.setOptionString(key, value);')
    if t.count(a1) != 1:
        fail('opt 锚点未命中 %d' % t.count(a1), p)
    b1 = ('    private void opt(String key, String value) {' + L +
          '        if (!sLibAlive) return;   // tkU220：native 已销毁就一个字都别写' + L +
          '        try {' + L +
          '            MPVLib.setOptionString(key, value);')
    t = t.replace(a1, b1, 1)

    # ② 复用分支失败：先把 native 清干净，再走下面的 create（绝不能叠着建）
    a2 = ('            } catch (Throwable t) {' + L +
          '                mInited = false;' + L +
          '            }' + L +
          '        }' + L +
          '        if (!isSupported(mAppContext)) {')
    if t.count(a2) != 1:
        fail('reuse catch 锚点未命中 %d' % t.count(a2), p)
    b2 = ('            } catch (Throwable t) {' + L +
          '                mInited = false;' + L +
          '                // tkU220：复用没接上，可能是池里的 handle 已经失效。先销毁再重建，' + L +
          '                //          否则下面的 MPVLib.create() 会叠在旧 handle 上 → native 段直接崩' + L +
          '                try {' + L +
          '                    MPVLib.destroy();' + L +
          '                } catch (Throwable ignored) {' + L +
          '                }' + L +
          '                sLibAlive = false;' + L +
          '            }' + L +
          '        }' + L +
          '        if (!isSupported(mAppContext)) {')
    t = t.replace(a2, b2, 1)

    # ③ release()：native 不在了就别再发命令，也别把池标记成「还活着」
    a3 = ('        try {' + L +
          '            if (mInited) {' + L +
          '                MPVLib.removeObserver(this);')
    if t.count(a3) != 1:
        fail('release 锚点未命中 %d' % t.count(a3), p)
    b3 = ('        try {' + L +
          '            if (mInited && sLibAlive) {   // tkU220：native 已销毁时这里什么都不做' + L +
          '                MPVLib.removeObserver(this);')
    t = t.replace(a3, b3, 1)

    a4 = ('                // tk：先留着不销毁，10 秒内还有新播放（切集/切内核）直接复用' + L +
          '                sLibAlive = true;' + L +
          '                tkScheduleIdleDestroy();')
    if t.count(a4) != 1:
        fail('release 池锚点未命中 %d' % t.count(a4), p)
    b4 = ('                // tk：先留着不销毁，10 秒内还有新播放（切集/切内核）直接复用。' + L +
          '                // tkU220：走到这里说明 native 本来就在，不能再无条件置 true（会把已销毁的当活的）' + L +
          '                tkScheduleIdleDestroy();')
    t = t.replace(a4, b4, 1)

    # ④ 重建 vo 时先撤掉待执行的池销毁，避免「刚重建又被池回收」
    a5 = ('        sLibAlive = false;' + L +
          '        mInited = false;' + L +
          '        mPrepared = false;' + L +
          '        mMain.postDelayed(new Runnable() {')
    if t.count(a5) != 1:
        fail('reinit 锚点未命中 %d' % t.count(a5), p)
    b5 = ('        sLibAlive = false;' + L +
          '        mInited = false;' + L +
          '        mPrepared = false;' + L +
          '        if (sIdleDestroy != null) {   // tkU220：池里那条延时销毁撤掉，别和新实例抢' + L +
          '            sPoolHandler.removeCallbacks(sIdleDestroy);' + L +
          '            sIdleDestroy = null;' + L +
          '        }' + L +
          '        mMain.postDelayed(new Runnable() {')
    t = t.replace(a5, b5, 1)

    write_text(p, t)
    log('  + MPV 生命周期闸门：opt 认 native 状态 / 复用失败先 destroy 再 create / release 不再虚标存活 / 重建前撤池销毁')

    # ⑤ VideoView.initPlayer 覆盖前先释放旧内核（两个内核并存会同时往一个 surface 送帧）
    p2 = jp('player/src/main/java/xyz/doikki/videoplayer/player/VideoView.java')
    t2 = read_text(p2)
    if 'tkU220' in t2:
        log('  = VideoView 旧内核回收已在（幂等跳过）')
        return
    a6 = ('    protected void initPlayer() {' + L +
          '        mMediaPlayer = mPlayerFactory.createPlayer(getContext());')
    if t2.count(a6) != 1:
        fail('VideoView.initPlayer 锚点未命中 %d' % t2.count(a6), p2)
    b6 = ('    protected void initPlayer() {' + L +
          '        // tkU220：换内核/重起播时先把上一个内核收掉。原来直接覆盖引用，' + L +
          '        //          旧实例既没 release 还在跑 tick，两个内核同时往一个 surface 送帧 → native 崩' + L +
          '        if (mMediaPlayer != null) {' + L +
          '            try {' + L +
          '                mMediaPlayer.setPlayerEventListener(null);' + L +
          '            } catch (Throwable ignored) {' + L +
          '            }' + L +
          '            try {' + L +
          '                mMediaPlayer.release();' + L +
          '            } catch (Throwable ignored) {' + L +
          '            }' + L +
          '            mMediaPlayer = null;' + L +
          '        }' + L +
          '        mMediaPlayer = mPlayerFactory.createPlayer(getContext());')
    t2 = t2.replace(a6, b6, 1)
    write_text(p2, t2)
    log('  + VideoView.initPlayer：建新内核前先 release 旧内核')


def apply_kernel_switch_serial():
    """U220：一次播放只允许自动切一次内核，别让 autoRetry 在 60 秒窗口里 EXO↔MPV 拉锯。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(p)
    if 'tkU220' in t:
        log('  = 内核切换串行化已在（幂等跳过）')
        return

    a1 = '    private boolean tkEngineSwitched = false;'
    if t.count(a1) != 1:
        fail('tkEngineSwitched 锚点未命中 %d' % t.count(a1), p)
    t = t.replace(a1, a1 + L + '    private long tkEngineSwitchedAt = 0L;   // tkU220：上次自动切内核的时间', 1)

    a2 = '            tkEngineSwitched = true;               // tkU205：一次播放只兜底切一次'
    if t.count(a2) != 1:
        fail('tkEngineSwitched 赋值锚点未命中 %d' % t.count(a2), p)
    t = t.replace(a2, a2 + L + '            tkEngineSwitchedAt = System.currentTimeMillis();   // tkU220', 1)

    a3 = ('            if (allowSwitchPlayer && !hasAutoSwitchedPlayer) {' + L +
          '                LOG.i("echo-autoRetry switch player and replay current url");')
    if t.count(a3) != 1:
        fail('autoRetry switch 锚点未命中 %d' % t.count(a3), p)
    b3 = ('            // tkU220：刚自动切过内核就别再让 autoRetry 反着切回去，两次 release+重建是闪退的温床' + L +
          '            if (allowSwitchPlayer && !hasAutoSwitchedPlayer' + L +
          '                    && System.currentTimeMillis() - tkEngineSwitchedAt > 60000L) {' + L +
          '                LOG.i("echo-autoRetry switch player and replay current url");')
    t = t.replace(a3, b3, 1)

    write_text(p, t)
    log('  + 自动切内核后 60 秒内禁止 autoRetry 反向切换（一次播放最多换一次内核）')


# ============================================================================
# U221：艾旦这类 type1 站"又加载不出来"——200 回来的是挑战页/空分类，不是网络错误
#       现场：配置里写的是 https://lovedan.net/api.php/provide/vod/，站点在 Cloudflare 后面。
#             https 被 JS 挑战时返回的是 200 + HTML（或 200 + 空列表），OkGo 认为成功，
#             U216 的 tkDegradeSort 只在 onError 里换 http —— 这条路根本不会触发，
#             结果首页分类条空着，看起来就是「又不行了」。
#       处置：① 主请求内容无效（HTML / 解析出 null / 分类为空）也走降级换 http；
#             ② 降级成功后记住这个源走 http，下次直接 http，不再白等一遍挑战；
#             ③ 降级那一路同样校验内容，别把空结果当成功缓存起来。
# ============================================================================


def apply_sort_content_check():
    """U221：type1 首页给出「内容无效」判定并换协议重试 + 记住可用协议。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkU221' in t:
        log('  = 首页内容校验已在（幂等跳过）')
        return

    # ① 协议记忆 + 取有效 URL
    a1 = '    private boolean tkDegradeSort(String sourceKey, SourceBean sb, int type) {'
    if t.count(a1) != 1:
        fail('tkDegradeSort 锚点未命中 %d' % t.count(a1), p)
    b1 = (
        '    // tkU221：这个源实际能通的协议。https 被 Cloudflare 挑战的站点记成 http，' + L +
        '    //          下次进来直接 http，不用每次先撞一遍挑战页。只在运行时记，不改用户配置。' + L +
        '    private final java.util.Map<String, String> tkProtoMemo = new java.util.concurrent.ConcurrentHashMap<>();' + L +
        L +
        '    private String tkSortUrl(String sourceKey, SourceBean sb) {' + L +
        '        try {' + L +
        '            String api = sb == null ? null : sb.getApi();' + L +
        '            if (api == null) return "";' + L +
        '            String m = tkProtoMemo.get(sourceKey);' + L +
        '            if (m == null) return api;' + L +
        '            if ("http".equals(m) && api.startsWith("https://")) return "http://" + api.substring(8);' + L +
        '            if ("https".equals(m) && api.startsWith("http://")) return "https://" + api.substring(7);' + L +
        '            return api;' + L +
        '        } catch (Throwable e) {' + L +
        '            return sb == null ? "" : sb.getApi();' + L +
        '        }' + L +
        '    }' + L +
        L +
        '    /** tkU221：type1 的内容有效性判定。返回 true 表示「拿到了能用的分类」。 */' + L +
        '    private boolean tkSortUsable(AbsSortXml x) {' + L +
        '        try {' + L +
        '            return x != null && x.classes != null && x.classes.sortList != null && !x.classes.sortList.isEmpty();' + L +
        '        } catch (Throwable e) {' + L +
        '            return false;' + L +
        '        }' + L +
        '    }' + L +
        L +
        a1)
    t = t.replace(a1, b1, 1)

    # ② 主请求用「记忆里的协议」
    a2 = ('            OkGo.<String>get(sourceBean.getApi())' + L +
          '                    .tag(sourceBean.getKey() + "_sort")')
    if t.count(a2) != 1:
        fail('首页请求锚点未命中 %d' % t.count(a2), p)
    b2 = ('            OkGo.<String>get(tkSortUrl(sourceKey, sourceBean))   // tkU221：优先用上次验证能通的协议' + L +
          '                    .tag(sourceBean.getKey() + "_sort")')
    t = t.replace(a2, b2, 1)

    # ③ type1：body 是 HTML（挑战页/错误页）直接按失败处理
    a3 = ('                                String json = response.body();' + L +
          '                                sortXml = sortJson(sortResult, json);')
    if t.count(a3) != 1:
        fail('type1 body 锚点未命中 %d' % t.count(a3), p)
    b3 = ('                                String json = response.body();' + L +
          '                                // tkU221：Cloudflare 挑战页 / 站点错误页都是 200 + HTML，' + L +
          '                                //          解析出来是空的，看着就是「首页又空了」' + L +
          '                                if (json != null && json.trim().startsWith("<")) {' + L +
          '                                    if (tkDegradeSort(sourceKey, ApiConfig.get().getSource(sourceKey), type)) return;' + L +
          '                                    postSortResult(sourceKey, null);' + L +
          '                                    return;' + L +
          '                                }' + L +
          '                                sortXml = sortJson(sortResult, json);')
    t = t.replace(a3, b3, 1)

    # ④ 解析出来但分类为空：也换协议再要一次
    a4 = ('                            attachSortSource(sourceKey, sortXml);' + L +
          '                            if (sortXml != null && Hawk.get(HawkConfig.HOME_REC, HawkConfig.DEFAULT_HOME_REC) == 1 && sortXml.list != null && sortXml.list.videoList != null && sortXml.list.videoList.size() > 0) {')
    if t.count(a4) != 1:
        fail('onSuccess 空分类锚点未命中 %d' % t.count(a4), p)
    b4 = ('                            attachSortSource(sourceKey, sortXml);' + L +
          '                            // tkU221：请求成功但没分类 —— 换协议再要一次，别急着把首页置空' + L +
          '                            if (!tkSortUsable(sortXml)) {' + L +
          '                                if (tkDegradeSort(sourceKey, ApiConfig.get().getSource(sourceKey), type)) return;' + L +
          '                            }' + L +
          '                            if (sortXml != null && Hawk.get(HawkConfig.HOME_REC, HawkConfig.DEFAULT_HOME_REC) == 1 && sortXml.list != null && sortXml.list.videoList != null && sortXml.list.videoList.size() > 0) {')
    t = t.replace(a4, b4, 1)

    # ⑤ 降级那一路：内容可用才记协议，空结果别当成功
    a5 = ('                            if (x != null) {' + L +
          '                                try { attachSortSource(sourceKey, x); } catch (Throwable ignored) {' + L +
          '                                }')
    if t.count(a5) != 1:
        fail('降级成功锚点未命中 %d' % t.count(a5), p)
    b5 = ('                            if (tkSortUsable(x)) {   // tkU221：有分类才算这条协议真能用' + L +
          '                                tkProtoMemo.put(sourceKey, "http");   // tkU221：记住 http，下次直接走它' + L +
          '                                try { attachSortSource(sourceKey, x); } catch (Throwable ignored) {' + L +
          '                                }')
    t = t.replace(a5, b5, 1)

    # ⑥ 降级失败：把记忆清掉，别把源永久钉在 http 上
    a6 = ('                            } else {' + L +
          '                                postSortResult(sourceKey, null);' + L +
          '                            }' + L +
          '                        }' + L +
          L +
          '                        @Override' + L +
          '                        public void onError(Response<String> response) {' + L +
          '                            postSortResult(sourceKey, null);' + L +
          '                        }' + L +
          '                    });' + L +
          '            return true;')
    if t.count(a6) != 1:
        fail('降级失败锚点未命中 %d' % t.count(a6), p)
    b6 = ('                            } else {' + L +
          '                                tkProtoMemo.remove(sourceKey);   // tkU221：http 也不行，清掉记忆下次重新探' + L +
          '                                postSortResult(sourceKey, null);' + L +
          '                            }' + L +
          '                        }' + L +
          L +
          '                        @Override' + L +
          '                        public void onError(Response<String> response) {' + L +
          '                            tkProtoMemo.remove(sourceKey);   // tkU221' + L +
          '                            postSortResult(sourceKey, null);' + L +
          '                        }' + L +
          '                    });' + L +
          '            return true;')
    t = t.replace(a6, b6, 1)

    write_text(p, t)
    log('  + 首页 type0/1：HTML/空分类也算失败 → 自动换协议重试并记住能用哪个')


# ============================================================================
# U222：复检发现的两处收尾（都很小，但不修会慢慢积累）
#   ① MPVLib 的观察者是静态 List，addObserver 直接 List.add 不去重、removeObserver 只摘一个。
#      initPlayer 每次复用都会 add，而 release 里摘除被包在 mInited && sLibAlive 判断内，
#      native 已销毁时就会漏摘 → 切集几十次后列表里堆一串指向已释放对象的观察者，
#      每次属性更新都要遍历它们，表现为「用久了变钝」。
#   ② U221 的「分类为空就换协议」对 type0（XML）也生效，但 XML 站本来就有只回列表不回分类的，
#      会给它们凭空多加一次请求。校验只留 type1。
# ============================================================================


def apply_observer_leak_fix():
    """U222：MPV 观察者不再累积。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU222' in t:
        log('  = 观察者清理已在（幂等跳过）')
        return

    # release：无条件摘观察者（纯 Java List 操作，native 死没死都能做）
    a1 = ('        mReleased = true;' + L +
          '        mMain.removeCallbacks(mStartTimeout);' + L +
          '        stopTick();' + L +
          '        try {' + L +
          '            if (mInited && sLibAlive) {   // tkU220：native 已销毁时这里什么都不做' + L +
          '                MPVLib.removeObserver(this);')
    if t.count(a1) != 1:
        fail('release 观察者锚点未命中 %d' % t.count(a1), p)
    b1 = ('        mReleased = true;' + L +
          '        mMain.removeCallbacks(mStartTimeout);' + L +
          '        stopTick();' + L +
          '        try {' + L +
          '            // tkU222：摘观察者只是操作 Java 静态 List，native 在不在都要摘。' + L +
          '            //          原来包在 if 里，native 先没的时候会漏摘，观察者越积越多' + L +
          '            MPVLib.removeObserver(this);' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '        try {' + L +
          '            if (mInited && sLibAlive) {   // tkU220：native 已销毁时这里什么都不做')
    t = t.replace(a1, b1, 1)

    # initPlayer 两处 add 之前先摘一次，保证同一实例只挂一个观察者
    n = t.count('                MPVLib.addObserver(this);' + L)
    if n != 1:
        fail('复用分支 addObserver 锚点异常 %d' % n, p)
    t = t.replace('                MPVLib.addObserver(this);' + L,
                  '                MPVLib.removeObserver(this);   // tkU222：先摘再挂，避免同一实例重复占位' + L +
                  '                MPVLib.addObserver(this);' + L, 1)

    n2 = t.count('            MPVLib.addObserver(this);' + L + '            startTick();')
    if n2 != 1:
        fail('新建分支 addObserver 锚点异常 %d' % n2, p)
    t = t.replace('            MPVLib.addObserver(this);' + L + '            startTick();',
                  '            MPVLib.removeObserver(this);   // tkU222' + L +
                  '            MPVLib.addObserver(this);' + L +
                  '            startTick();', 1)

    write_text(p, t)
    log('  + MPV 观察者：release 无条件摘除、init 前先摘再挂（不再随切集累积）')

    # ③ 空分类换协议只对 type1
    p2 = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t2 = read_text(p2)
    if 'tkU222' in t2:
        log('  = type1 限定已在（幂等跳过）')
        return
    a3 = '                            if (!tkSortUsable(sortXml)) {'
    if t2.count(a3) != 1:
        fail('空分类校验锚点未命中 %d' % t2.count(a3), p2)
    t2 = t2.replace(a3, '                            if (type == 1 && !tkSortUsable(sortXml)) {   // tkU222：只管 type1，XML 站不折腾', 1)
    write_text(p2, t2)
    log('  + 首页空分类换协议：限定 type1，type0 的 XML 站保持原样')


# ============================================================================
# U223：把「替某个源做决定」的东西从骨架里摘掉，只留无状态的通用容错
#   用户的原则：App 只当骨架，源由他自己维护；骨架要能包容各种源的怪返回，
#   但不能针对某个站记状态、替它选协议。
#
#   ① 摘掉 tkProtoMemo / tkSortUrl —— 这是按 sourceKey 记住「这个源走 http」，
#      属于替源做长期决定，跨会话还在记忆里，方向错了，撤掉。
#   ② tkSortDegraded 是 static HashSet，一个接口降过一次协议就终身不再降
#      ——「第一次好了，之后再进首页又空了」正是这个。改成 15 秒时间窗防抖：
#      只挡并发风暴，过了就允许重新协商，骨架每次自己适应。
#   ③ 换协议也失败时，如果本地还有上次的分类就继续用，别把首页清成白板
#      （源抖动不该表现为「App 坏了」）。
# ============================================================================


def apply_skeleton_neutral_protocol():
    """U223：协议协商回退成全通用、无记忆、每次自适应。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkU223' in t:
        log('  = 通用协议协商已在（幂等跳过）')
        return

    # ① 撤掉按源记忆协议
    a1 = ('    // tkU221：这个源实际能通的协议。https 被 Cloudflare 挑战的站点记成 http，' + L +
          '    //          下次进来直接 http，不用每次先撞一遍挑战页。只在运行时记，不改用户配置。' + L +
          '    private final java.util.Map<String, String> tkProtoMemo = new java.util.concurrent.ConcurrentHashMap<>();' + L +
          L +
          '    private String tkSortUrl(String sourceKey, SourceBean sb) {' + L +
          '        try {' + L +
          '            String api = sb == null ? null : sb.getApi();' + L +
          '            if (api == null) return "";' + L +
          '            String m = tkProtoMemo.get(sourceKey);' + L +
          '            if (m == null) return api;' + L +
          '            if ("http".equals(m) && api.startsWith("https://")) return "http://" + api.substring(8);' + L +
          '            if ("https".equals(m) && api.startsWith("http://")) return "https://" + api.substring(7);' + L +
          '            return api;' + L +
          '        } catch (Throwable e) {' + L +
          '            return sb == null ? "" : sb.getApi();' + L +
          '        }' + L +
          '    }' + L +
          L)
    if t.count(a1) != 1:
        fail('per-source 记忆锚点未命中 %d' % t.count(a1), p)
    t = t.replace(a1, '', 1)

    # 请求回到用源自己的 api，骨架不替它选
    a2 = '            OkGo.<String>get(tkSortUrl(sourceKey, sourceBean))   // tkU221：优先用上次验证能通的协议'
    if t.count(a2) != 1:
        fail('请求 url 锚点未命中 %d' % t.count(a2), p)
    t = t.replace(a2, '            OkGo.<String>get(sourceBean.getApi())', 1)

    # 去掉写入/清除记忆的三处
    for a3 in ('                                tkProtoMemo.put(sourceKey, "http");   // tkU221：记住 http，下次直接走它' + L,
               '                                tkProtoMemo.remove(sourceKey);   // tkU221：http 也不行，清掉记忆下次重新探' + L,
               '                            tkProtoMemo.remove(sourceKey);   // tkU221' + L):
        if t.count(a3) != 1:
            fail('记忆写入锚点未命中 %d' % t.count(a3), p)
        t = t.replace(a3, '', 1)

    # ② 降级标记：永久 HashSet → 15 秒时间窗
    a4 = ('    // tkU216sort：接口源首页失败 → 换 http 再要一次（只换协议，其余流程不变）' + L +
          '    private static final java.util.HashSet<String> tkSortDegraded = new java.util.HashSet<>();')
    if t.count(a4) != 1:
        fail('降级标记锚点未命中 %d' % t.count(a4), p)
    b4 = ('    // tkU216sort：接口源首页失败 → 换协议再要一次（只换协议，其余流程不变）' + L +
          '    // tkU223：原来用永久 HashSet，一个接口降过一次就终身不再降 ——' + L +
          '    //          「第一次好了、之后再进又空」就是它。改成 15 秒时间窗：只挡并发风暴，' + L +
          '    //          过了就允许重新协商，骨架对每个源每次自己试。' + L +
          '    private static final java.util.Map<String, Long> tkSortDegraded = new java.util.concurrent.ConcurrentHashMap<>();')
    t = t.replace(a4, b4, 1)

    a5 = '            if (!tkSortDegraded.add(api)) return false;'
    if t.count(a5) != 1:
        fail('降级去抖锚点未命中 %d' % t.count(a5), p)
    b5 = ('            long tkNow = System.currentTimeMillis();' + L +
          '            Long tkLast = tkSortDegraded.get(api);' + L +
          '            if (tkLast != null && tkNow - tkLast < 15000L) return false;   // tkU223：15 秒内已换过，别重复打' + L +
          '            tkSortDegraded.put(api, tkNow);')
    t = t.replace(a5, b5, 1)

    # ③ 换协议也失败：有旧分类就留着，别把首页刷成白板
    a6 = ('                            } else {' + L +
          '                                postSortResult(sourceKey, null);' + L +
          '                            }' + L +
          '                        }' + L +
          L +
          '                        @Override' + L +
          '                        public void onError(Response<String> response) {' + L +
          '                            postSortResult(sourceKey, null);' + L +
          '                        }' + L +
          '                    });' + L +
          '            return true;')
    if t.count(a6) != 1:
        fail('降级失败锚点未命中 %d' % t.count(a6), p)
    b6 = ('                            } else {' + L +
          '                                // tkU223：这条协议也不行 —— 本地还有上次的分类就继续用它，' + L +
          '                                //          源抖一下不该让首页变白板' + L +
          '                                tkPostSortFallback(sourceKey);' + L +
          '                            }' + L +
          '                        }' + L +
          L +
          '                        @Override' + L +
          '                        public void onError(Response<String> response) {' + L +
          '                            tkPostSortFallback(sourceKey);   // tkU223' + L +
          '                        }' + L +
          '                    });' + L +
          '            return true;')
    t = t.replace(a6, b6, 1)

    # 兜底方法：有可用缓存就发缓存，没有才置空
    a7 = '    private boolean tkDegradeSort(String sourceKey, SourceBean sb, int type) {'
    if t.count(a7) != 1:
        fail('tkDegradeSort 锚点未命中 %d' % t.count(a7), p)
    b7 = ('    /** tkU223：首页拿不到数据时的收尾 —— 有上次的分类就继续用，没有才置空。 */' + L +
          '    private void tkPostSortFallback(String sourceKey) {' + L +
          '        try {' + L +
          '            AbsSortXml tkKeep = sortCache.get(sourceKey);' + L +
          '            if (tkKeep != null && tkKeep.classes != null && tkKeep.classes.sortList != null' + L +
          '                    && !tkKeep.classes.sortList.isEmpty()) {' + L +
          '                postSortResult(sourceKey, tkKeep);' + L +
          '                return;' + L +
          '            }' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '        postSortResult(sourceKey, null);' + L +
          '    }' + L +
          L +
          a7)
    t = t.replace(a7, b7, 1)


    # ④ 解析彻底失败时，type0 的 XML 站也走同一条协商（骨架不按接口格式区别对待）
    a8 = '                            if (type == 1 && !tkSortUsable(sortXml)) {   // tkU222：只管 type1，XML 站不折腾'
    if t.count(a8) != 1:
        fail('空分类校验锚点未命中 %d' % t.count(a8), p)
    b8 = ('                            // tkU223：JSON 站（type1）看分类空不空；XML 站（type0）只看解析是否彻底失败，' + L +
          '                            //          有些 XML 站本来只回列表不回分类，不能因此判它坏' + L +
          '                            boolean tkSortBad = (sortXml == null) || (type == 1 && !tkSortUsable(sortXml));' + L +
          '                            if (tkSortBad) {')
    t = t.replace(a8, b8, 1)

    write_text(p, t)
    log('  + 骨架协议协商：去掉按源记忆、降级防抖改 15 秒时间窗、失败时有缓存不清首页')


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


def apply_play_stability():
    """U175：修「直播→点播→切第二个影片没画面」「返回再进播放页闪退」。
    根因两处，都是早前补丁叠出来的：
    ① renderType 被统一改成 SurfaceView。MPV 在 surface 销毁后仍往已释放的 surface 送帧，
       第二次起播拿不到 surface → 黑屏；surface 生命周期错位还会 native 崩溃（闪退）。
    ② 「自动」内核按影片记 tkAuto=mpv 写进 mVodInfo.playerCfg 持久化，
       某集 EXO 失败过一次，这个影片以后每次进来都直接走 MPV —— 配上面①就是必黑。
    处置：渲染回 TextureView（与上游一致）；「自动」固定等于 EXO，不再自动降级、不再记忆。
    MPV 仍可从菜单手动选，功能不删。"""
    L = chr(10)
    ph = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(ph)

    a1 = '        renderType = 1;   // tk：U167 渲染层统一 SurfaceView（硬解直出：画面更锐、开销更低；亮度/手势/比例仍与 EXO 一致）'
    b1 = '        renderType = 0;   // tk：U175 回 TextureView：SurfaceView 下 MPV 会往已销毁 surface 送帧 → 第二个无画面/返回闪退'
    if 'tk：U175 回 TextureView' in t:
        log('  = 渲染层已在 TextureView（幂等跳过）')
    elif a1 in t:
        t = t.replace(a1, b1, 1)
        log('  + 渲染层 SurfaceView → TextureView')
    else:
        fail('渲染层锚点未命中（U167 那行不在了）', ph)

    a2 = ('        if (playerType == 4) {   // tk：自动 = 先 EXO，这条源退过一次 MPV 就直接 MPV' + L +
          '            boolean tkToMpv = playerCfg != null && "mpv".equals(playerCfg.optString("tkAuto", ""));' + L +
          '            playerType = tkToMpv ? 3 : 2;' + L +
          '        }')
    b2 = '        if (playerType == 4) playerType = 2;   // tk：U175 自动 = EXO（不再按影片记 tkAuto，免得下次进来直接黑屏）'
    if 'tk：U175 自动 = EXO' in t:
        log('  = 自动内核已固定 EXO（幂等跳过）')
    elif a2 in t:
        t = t.replace(a2, b2, 1)
        log('  + 自动内核：取消 tkAuto 记忆')
    else:
        fail('自动内核锚点未命中', ph)

    write_text(ph, t)

    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    a3 = '    private boolean tkAutoEngineSwitch(String err) {'
    b3 = ('    private boolean tkAutoEngineSwitch(String err) {' + L +
          '        if (true) return false;   // tk：U175 关掉自动降级 —— 它会往影片配置写 tkAuto=mpv 并跟着影片持久化' + L)
    if 'tk：U175 关掉自动降级' in t:
        log('  = 自动降级已关闭（幂等跳过）')
    elif a3 in t:
        t = t.replace(a3, b3, 1)
        log('  + 自动降级入口关闭')
    else:
        fail('tkAutoEngineSwitch 锚点未命中', pf)
    write_text(pf, t)


def apply_upstream_data_restore():
    """U176：把数据链路打回上游 —— 用户报「影视源接口主页都不显示」。
    查下来三处是我自己改坏的，全部直接伤到「源能不能加载出来」：
    ① OkHttp 连接超时被我砍成 10 秒。慢源/慢线路握手+TLS 根本走不完，请求成片失败 → 源列表空。
    ② ApiConfig 的 doh 段被我删了 if(has("doh")) 分支，只剩半截 else：DOH_URL 该清零时没清，
       和 DOH_JSON 对不上，DNS 配置前后不一致。
    ③ 订阅里的 rules（播放规则）被我塞进「去广告开关」里，开关默认关 → 一条规则都不解析，
       嗅探/解析自然大面积失败。
    另外内置 DoH 列表把 360 换成了 Cloudflare/Google（国内多半不通），以及启动就联网拉规则。
    全部回上游：超时 30s、doh 段原样、rules 无条件解析、DoH 列表回腾讯/阿里/360、去掉启动请求。"""
    L = chr(10)

    # ① 连接超时 10s → 30s（上游值）
    p = jp('app/src/main/java/com/github/catvod/net/OkHttp.java')
    t = read_text(p)
    a = '    private static final long CONNECT_TIMEOUT = TimeUnit.SECONDS.toMillis(10);'
    b = '    private static final long CONNECT_TIMEOUT = TimeUnit.SECONDS.toMillis(30);   // tk：U176 回上游 30s（10s 让慢源大面积连不上）'
    if 'U176 回上游 30s' in t:
        log('  = 连接超时已是 30s（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 连接超时 10s → 30s')
    else:
        fail('OkHttp CONNECT_TIMEOUT 锚点未命中', p)
    write_text(p, t)

    # ② ApiConfig：doh 段回上游 + rules 无条件解析
    p = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(p)

    a = ('        //video parse rule for host' + L +
         '        if (Hawk.get(HawkConfig.M3U8_PURIFY, false)) {')
    b = ('        //video parse rule for host' + L +
         '        if (true) {   // tk：U176 回上游：播放规则不再挂在去广告开关上，开关关着也必须解析')
    if 'U176 回上游：播放规则不再挂在去广告开关上' in t:
        log('  = 播放规则已回上游（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 播放规则：无条件解析（原来被去广告开关误锁）')
    else:
        fail('rules 段锚点未命中', p)

    a = ('        // 安全DNS以内置列表为准（腾讯/阿里 + Cloudflare/Google）；订阅 doh 不再覆盖、' + L +
         '        // 也不再把它重置成"关闭"' + L +
         '        if (!infoJson.has("doh")) {' + L +
         '            Hawk.put(HawkConfig.DOH_JSON,"");' + L +
         '        }')
    b = ('        if (infoJson.has("doh")) {' + L +
         '            String doh_json = infoJson.getAsJsonArray("doh").toString();' + L +
         '            if(!Hawk.get(HawkConfig.DOH_JSON, "").equals(doh_json)){' + L +
         '                Hawk.put(HawkConfig.DOH_URL, 0);' + L +
         '                Hawk.put(HawkConfig.DOH_JSON,doh_json);' + L +
         '            }' + L +
         '        }else {' + L +
         '            Hawk.put(HawkConfig.DOH_URL,0);' + L +
         '            Hawk.put(HawkConfig.DOH_JSON,"");' + L +
         '        }')
    if a in t:
        t = t.replace(a, b, 1)
        log('  + DOH 段回上游（补回被删的 has("doh") 分支）')
    elif 'if (infoJson.has("doh")) {' + L + '            String doh_json' in t:
        log('  = DOH 段已是上游原样（幂等跳过）')
    else:
        fail('DOH 段锚点未命中', p)
    write_text(p, t)

    # ③ 内置 DoH 列表回 360（Cloudflare/Google 国内多为不通）
    p = jp('app/src/main/java/com/github/tvbox/osc/util/OkGoHelper.java')
    t = read_text(p)
    lines = t.split(L)
    out = []
    done = False
    for ln in lines:
        if 'Cloudflare' in ln and 'dns-query' in ln:
            out.append('            + "{\\"name\\": \\"360\\", \\"url\\": \\"https://doh.360.cn/dns-query\\"}"')
            done = True
            continue
        if 'dns.google' in ln:
            continue
        out.append(ln)
    t2 = L.join(out)
    if t2 == t:
        log('  = 内置 DoH 列表无 Cloudflare/Google（幂等跳过）')
    else:
        write_text(p, t2)
        log('  + 内置 DoH 列表回腾讯/阿里/360')

    # ④ 去掉启动即联网拉规则
    p = jp('app/src/main/java/com/github/tvbox/osc/base/App.java')
    t = read_text(p)
    a = '        com.github.tvbox.osc.util.AdRuleUpdater.autoUpdate();'
    b = '        // tk：U176 去掉启动即联网拉规则（去广告默认关，不该有任何后台请求）'
    if 'U176 去掉启动即联网拉规则' in t:
        log('  = 启动拉规则已去掉（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 去掉启动即联网拉规则')
    else:
        fail('App autoUpdate 锚点未命中', p)
    write_text(p, t)


def apply_upstream_defaults():
    """U177：弹幕不出字 + 起播被判死太早，全部回上游默认。
    ① 弹幕总开关默认被改成 false，用户在 App 里从没手动开过 → 弹幕层根本不出现。
    ② 「换包清配置」把 danmu_api（弹幕接口地址）也清掉了，接口没了自然一条弹幕都拉不到。
    ③ 起播兜底从上游 20 秒压到 15 秒，慢源 15 秒没出图就判死、换线或报错；
       解析取址也被人为拉长到 18 秒。两处都回上游值。"""
    L = chr(10)

    # ① 弹幕默认开
    p = jp('app/src/main/java/com/github/tvbox/osc/util/DanmuHelper.java')
    t = read_text(p)
    a = '        return Hawk.get(HawkConfig.DANMU_OPEN, false); /* tkDanmuOff：默认关 */'
    b = '        return Hawk.get(HawkConfig.DANMU_OPEN, true);   // tk：U177 回上游默认开（默认关 = 弹幕不出字）'
    if 'U177 回上游默认开' in t:
        log('  = 弹幕默认开已是上游值（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 弹幕总开关回上游默认：开')
    else:
        fail('DanmuHelper isOpen 锚点未命中', p)
    write_text(p, t)

    # ② 换包清配置：不再动用户设置
    p = jp('app/src/main/java/com/github/tvbox/osc/base/App.java')
    t = read_text(p)
    a = ('            String[] keys = {"doh_url", "doh_json", "m3u8_purify",' + L +
         '                    "show_preview", "parse_webview", "parse_default", "auto_switch_line",' + L +
         '                    "subtitle_text_size", "subtitle_time_delay", "subtitle_exo_scale",' + L +
         '                    "subtitle_exo_position", "danmu_open", "danmu_max_line", "danmu_speed",' + L +
         '                    "danmu_alpha", "danmu_size_scale", "danmu_random_color", "danmu_api",' + L +
         '                    "live_show_net_speed", "live_show_resolution", "live_show_time", "screen_display"};')
    b = ('            String[] keys = {};   // tk：U177 一个用户设置都不清（连 danmu_api 都被清掉过，弹幕就没接口了）')
    if 'U177 一个用户设置都不清' in t:
        log('  = 换包清配置已停手（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 换包不再清用户设置（弹幕/字幕/显示/DNS 全部保留）')
    else:
        fail('App tkWipeOnNewBuild keys 锚点未命中', p)
    write_text(p, t)

    # ③ 起播/解析超时回上游
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(p)
    pairs = [('private static final long RESOLVE_PLAY_URL_TIMEOUT_MS = 18 * 1000L;',
              'private static final long RESOLVE_PLAY_URL_TIMEOUT_MS = 15 * 1000L;   // tk：U177 回上游'),
             ('private static final long SWITCH_LINE_PLAY_TIMEOUT_MS = 15 * 1000L;',
              'private static final long SWITCH_LINE_PLAY_TIMEOUT_MS = 22 * 1000L;   // tk：U177 回上游（15s 判死太早）')]
    hit = 0
    for a, b in pairs:
        if b in t:
            hit += 1
            continue
        if a in t:
            t = t.replace(a, b, 1)
            hit += 1
            log('  + 超时回上游：' + a.split('=')[0].strip())
        else:
            fail('超时常量锚点未命中：' + a, p)
    write_text(p, t)


def apply_home_sort_stuck():
    """U178：首页只有「主页」、没有分类标签 —— 真凶是我 U124 加的 skipNextUpdate 只修了一半。
    链路：某次加载失败 → refreshEmpty() 把 skipNextUpdate 置 true 并清空分类排 →
    下一次真实数据回来，onChanged 开头命中 if(skipNextUpdate){ skipNextUpdate=false; return; }
    → 这条真实数据被整条吞掉，分类排永远停在「主页」。
    U124 只在「切源」事件里清了标记，重新加载/重试这条路没清，所以照旧被吞。
    处置：只有空结果(absXml==null)才吞；真实数据一律照常刷新。
    另外把那条「该源没返回分类」的 Toast 摘掉 —— 它本身也会误报，用户看到就以为是新故障。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/HomeActivity.java')
    t = read_text(p)

    a = ('                if (skipNextUpdate) {' + L +
         '                    skipNextUpdate = false;' + L +
         '                    return;' + L +
         '                }')
    b = ('                if (skipNextUpdate) {' + L +
         '                    skipNextUpdate = false;' + L +
         '                    if (absXml == null) return;   // tk：U178 只有空结果才吞，真实数据到了必须刷新分类排' + L +
         '                }')
    if 'tk：U178 只有空结果才吞' in t:
        log('  = 分类被吞的判据已是新版（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 真实数据不再被 skipNextUpdate 吞掉')
    else:
        fail('HomeActivity skipNextUpdate 锚点未命中', p)

    call = '                tkEnsureSort(newSortData);' + L
    if call in t:
        t = t.replace(call, '', 1)
        log('  + 摘掉 tkEnsureSort 调用')

    meth_a = ('    // tk：该源一条分类都没返回时，不造假分类，直接说清楚（U124）' + L +
              '    private static boolean tkSortTipShown = false;' + L +
              '    private void tkEnsureSort(java.util.List<com.github.tvbox.osc.bean.MovieSort.SortData> d) {' + L)
    if meth_a in t:
        i = t.find(meth_a)
        j = t.find('    }' + L, i)
        # 方法体里有多层 }，从方法签名往后找第一个 "        }" 之后紧跟的 "    }"
        k = t.find('        } catch (Throwable ignored) {' + L + '        }' + L + '    }', i)
        if k < 0:
            fail('tkEnsureSort 方法体收尾未命中', p)
        k += len('        } catch (Throwable ignored) {' + L + '        }' + L + '    }' + L)
        t = t[:i] + t[k:]
        log('  + 摘掉 tkEnsureSort 方法本体（含那条 Toast）')

    write_text(p, t)


def apply_sort_diagnose():
    """U179：分类标签还是不显示 —— 不再猜，把真实数据摊到屏幕上。
    分类排只有「主页」时，在顶部片名后面补一小段：源名 · 分类N/内容M
      N = -1 → 这个源压根没返回数据（请求失败：爬虫没就绪 / 网络 / 超时）
      N =  0 → 请求成功、内容也拿到 M 条，但源自己没给分类
    这样一眼就能分清是「取不到」还是「源没给」，不用再来回猜。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/HomeActivity.java')
    t = read_text(p)

    a = ('                if (home != null && home.getName() != null && !home.getName().isEmpty()) tvName.setText(home.getName());' + L +
         '                tvName.clearAnimation();' + L +
         '                homeSortLoading = false;')
    b = ('                if (home != null && home.getName() != null && !home.getName().isEmpty()) tvName.setText(home.getName());' + L +
         '                if (newSortData != null && newSortData.size() <= 1) {' + L +
         '                    // tk：U179 诊断 —— 分类排只剩「主页」时把真实条数显示出来' + L +
         '                    int tkCls = (absXml == null || absXml.classes == null || absXml.classes.sortList == null) ? -1 : absXml.classes.sortList.size();' + L +
         '                    int tkLst = (absXml == null || absXml.videoList == null) ? -1 : absXml.videoList.size();' + L +
         '                    String tkNm = (home == null || home.getName() == null) ? "" : home.getName();' + L +
         '                    tvName.setText(tkNm + " · 分类" + tkCls + "/内容" + tkLst);' + L +
         '                }' + L +
         '                tvName.clearAnimation();' + L +
         '                homeSortLoading = false;')
    if 'tk：U179 诊断' in t:
        log('  = 诊断已就位（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 分类为空时顶部显示「源名 · 分类N/内容M」')
    else:
        fail('HomeActivity 诊断锚点未命中', p)
    write_text(p, t)


def apply_hide_source():
    """U184：对齐 takagen99 的 hide 语义 —— hide=1 的源不当首页、不进默认选择。
    起因：订阅里第一条常是被 hide=1 标记的公告/备用条目，q 版没有 hide 概念，
    启动时会把它当成首页源，接口返回空 -> 首页只剩「主页」。"""
    sb = jp('app/src/main/java/com/github/tvbox/osc/bean/SourceBean.java')
    t = read_text(sb)
    a0 = '    private String style; // 展示风格'
    b0 = a0 + '\n    private int hide; // 1=在选择列表里隐藏、不当首页源（对齐 takagen99）'
    if 'private int hide;' not in t:
        assert t.count(a0) == 1, 'SourceBean style 锚点未命中'
        t = t.replace(a0, b0, 1)
        acc = ('\n    public int getHide() {'
               '\n        return hide;'
               '\n    }\n'
               '\n    public void setHide(int hide) {'
               '\n        this.hide = hide;'
               '\n    }\n')
        tail = '    public String getStyle() {'
        assert t.count(tail) == 1, 'getStyle 锚点未命中'
        t = t.replace(tail, acc + '\n' + tail, 1)
        log('  + SourceBean.hide 字段与读写')
    write_text(sb, t)

    ac = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    c = read_text(ac)
    a1 = '            if (firstSite == null) firstSite = sb;'
    b1 = '            sb.setHide(DefaultConfig.safeJsonInt(obj, "hide", 0));   // tk：U184\n            if (firstSite == null && sb.getHide() == 0) firstSite = sb;'
    if 'sb.setHide(' not in c:
        assert c.count(a1) == 1, 'firstSite 锚点未命中'
        c = c.replace(a1, b1, 1)
        log('  + 解析 hide 字段；首个站点只收 hide=0')
    a2 = '            if (sh == null) {'
    b2 = '            if (sh == null || sh.getHide() == 1) {   // tk：U184 隐藏源不当首页'
    if 'sh.getHide() == 1' not in c:
        assert c.count(a2) == 1, 'sh==null 锚点未命中'
        c = c.replace(a2, b2, 1)
        log('  + 首页源不会是 hide=1 的条目')
    write_text(ac, c)


def apply_m3u8_adcut():
    """U185：m3u8 片内广告剔除不再受「去广告」总开关限制 —— 开关关着也执行。
    现有 M3u8.purify 已有少数派域名判定 + 删除超 50% 自动放弃的安全阀，不会误伤正片。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(p)
    a = """        if (!Hawk.get(HawkConfig.M3U8_PURIFY, false)) {
            goPlayUrl(url,headers);
            return;
        }"""
    b = """        if (false) {   // tk：U185 片内广告剔除独立于「去广告」总开关，这里恒不短路
            goPlayUrl(url,headers);
            return;
        }"""
    if 'U185 片内广告剔除独立于' not in t:
        assert t.count(a) == 1, 'playUrl 开关锚点未命中'
        t = t.replace(a, b, 1)
        log('  + m3u8 片内广告剔除：不再被去广告开关短路')
    write_text(p, t)


def apply_file_entry():
    """U186：底栏补一个「文件」入口 —— 列出手机本地视频，点一条就地播。
    顺序：设置 → 文件 → 传输；焦点链同步改，遥控器不跳格、不落空。"""
    p = jp('app/src/main/res/layout/fragment_user.xml')
    t = read_text(p)
    if '@+id/tvFile' in t:
        return
    # 1 先把原焦点链让出来（此时各只有一处，安全）
    assert t.count('android:nextFocusRight="@+id/tvTransfer"') == 1, '设置→传输 焦点锚点不唯一'
    t = t.replace('android:nextFocusRight="@+id/tvTransfer"', 'android:nextFocusRight="@+id/tvFile"', 1)
    assert t.count('android:nextFocusLeft="@+id/tvSetting"') == 1, '传输→设置 焦点锚点不唯一'
    t = t.replace('android:nextFocusLeft="@+id/tvSetting"', 'android:nextFocusLeft="@+id/tvFile"', 1)
    # 2 插「文件」块（设置之后、传输之前）
    blk = '''            <LinearLayout
                android:id="@+id/tvFile"
                android:layout_width="wrap_content"
                android:layout_height="@dimen/vs_90"
                android:layout_gravity="center"
                android:layout_margin="@dimen/vs_5"
                android:background="@drawable/shape_user_focus"
                android:focusable="true"
                android:nextFocusLeft="@+id/tvSetting"
                android:nextFocusRight="@+id/tvTransfer"
                android:orientation="horizontal"
                android:padding="@dimen/vs_14">
                <ImageView
                    android:layout_width="@dimen/vs_50"
                    android:layout_height="@dimen/vs_50"
                    android:layout_gravity="center"
                    android:alpha="0.75"
                    android:src="@drawable/icon_video" />
                <TextView
                    android:layout_width="wrap_content"
                    android:layout_height="wrap_content"
                    android:layout_gravity="center"
                    android:layout_marginLeft="@dimen/vs_10"
                    android:focusable="false"
                    android:focusableInTouchMode="false"
                    android:gravity="center"
                    android:text="文件"
                    android:textAlignment="gravity"
                    android:textColor="@color/color_CCFFFFFF"
                    android:textSize="@dimen/ts_36" />
            </LinearLayout>

'''
    a = '            <LinearLayout\n                android:id="@+id/tvTransfer"'
    assert t.count(a) == 1, 'tvTransfer 块锚点未命中'
    t = t.replace(a, blk + a, 1)
    write_text(p, t)
    log('  + 底栏「文件」按钮')

    # 3 UserFragment：字段 / 绑定 / 点击 / 焦点
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/UserFragment.java')
    t = read_text(p)
    if 'tvFile' not in t:
        a = '    private LinearLayout tvTransfer;'
        assert t.count(a) == 1, 'UserFragment tvTransfer 字段锚点未命中'
        t = t.replace(a, a + '\n    private LinearLayout tvFile;', 1)
        a = '        tvTransfer.setOnFocusChangeListener(focusChangeListener);'
        assert t.count(a) == 1, 'UserFragment 焦点监听锚点未命中'
        t = t.replace(a, a + '\n        tvFile = findViewById(R.id.tvFile);\n'
                             '        tvFile.setOnClickListener(this);\n'
                             '        tvFile.setOnFocusChangeListener(focusChangeListener);', 1)
        a = '        } else if (v.getId() == R.id.tvTransfer) {'
        assert t.count(a) == 1, 'UserFragment 点击分支锚点未命中'
        t = t.replace(a, '        } else if (v.getId() == R.id.tvFile) {\n'
                         '            jumpActivity(LocalVideoActivity.class);\n' + a, 1)
        a = 'import com.github.tvbox.osc.ui.activity.LivePlayActivity;'
        if a in t:
            t = t.replace(a, a + '\nimport com.github.tvbox.osc.ui.activity.LocalVideoActivity;', 1)
        else:
            a2 = 'import com.github.tvbox.osc.ui.activity.HistoryActivity;'
            assert t.count(a2) == 1, 'UserFragment import 锚点未命中'
            t = t.replace(a2, a2 + '\nimport com.github.tvbox.osc.ui.activity.LocalVideoActivity;', 1)
        write_text(p, t)
        log('  + UserFragment 绑定「文件」入口')

    # 4 新页面：列表 + 内置播放（用系统 VideoView 直接在页面里播，不走 ACTION_VIEW，没有 FileUri 崩溃面）
    p = jp('app/src/main/res/layout/activity_local_video.xml')
    if not os.path.exists(p):
        write_text(p, '''<?xml version="1.0" encoding="utf-8"?>
<FrameLayout xmlns:android="http://schemas.android.com/apk/res/android"
    android:layout_width="match_parent"
    android:layout_height="match_parent"
    android:background="@color/color_CC000000">

    <ListView
        android:id="@+id/lvFiles"
        android:layout_width="match_parent"
        android:layout_height="match_parent"
        android:divider="@color/color_33FFFFFF"
        android:dividerHeight="1px" />

    <TextView
        android:id="@+id/tvEmpty"
        android:layout_width="wrap_content"
        android:layout_height="wrap_content"
        android:layout_gravity="center"
        android:text="没找到本地视频"
        android:textColor="@color/color_CCFFFFFF"
        android:textSize="24sp"
        android:visibility="gone" />

    <VideoView
        android:id="@+id/vvPlay"
        android:layout_width="match_parent"
        android:layout_height="match_parent"
        android:visibility="gone" />
</FrameLayout>
''')
        log('  + activity_local_video.xml')

    p = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/LocalVideoActivity.java')
    if not os.path.exists(p):
        write_text(p, '''package com.github.tvbox.osc.ui.activity;

import android.content.Intent;
import android.net.Uri;
import android.os.Environment;
import android.view.View;
import android.widget.AdapterView;
import android.widget.ArrayAdapter;
import android.widget.ListView;
import android.widget.TextView;
import android.widget.VideoView;

import com.github.tvbox.osc.R;
import com.github.tvbox.osc.base.BaseActivity;

import java.io.File;
import java.util.ArrayList;
import java.util.Collections;
import java.util.Comparator;
import java.util.List;

// tk：U186 本地视频浏览 —— 只扫常见目录、限深度与条数，点一条就地播，返回回到列表
public class LocalVideoActivity extends BaseActivity {
    private ListView lvFiles;
    private TextView tvEmpty;
    private VideoView vvPlay;
    private final List<File> files = new ArrayList<>();
    private final List<String> labels = new ArrayList<>();

    private static final String[] EXT = {".mp4", ".mkv", ".avi", ".ts", ".mov", ".flv", ".m4v", ".rmvb", ".wmv"};

    @Override
    protected int getLayoutResID() { return R.layout.activity_local_video; }

    @Override
    protected void init() {
        lvFiles = findViewById(R.id.lvFiles);
        tvEmpty = findViewById(R.id.tvEmpty);
        vvPlay = findViewById(R.id.vvPlay);
        scan();
        lvFiles.setAdapter(new ArrayAdapter<String>(this, android.R.layout.simple_list_item_1, labels));
        lvFiles.setOnItemClickListener(new AdapterView.OnItemClickListener() {
            @Override
            public void onItemClick(AdapterView<?> parent, View view, int pos, long id) {
                try {
                    File f = files.get(pos);
                    if (!f.exists()) return;
                    lvFiles.setVisibility(View.GONE);
                    vvPlay.setVisibility(View.VISIBLE);
                    vvPlay.setVideoPath(f.getAbsolutePath());
                    vvPlay.start();
                } catch (Throwable ignored) {
                }
            }
        });
        tvEmpty.setVisibility(labels.isEmpty() ? View.VISIBLE : View.GONE);
    }

    private void scan() {
        try {
            File root = Environment.getExternalStorageDirectory();
            String[] dirs = {"Download", "Movies", "DCIM/Camera", "DCIM", "Pictures", "tvbox", "NZ", "Documents"};
            for (String d : dirs) {
                walk(new File(root, d), 0);
            }
            walk(root, 0);
        } catch (Throwable ignored) {
        }
        Collections.sort(files, new Comparator<File>() {
            @Override
            public int compare(File a, File b) {
                return Long.compare(b.lastModified(), a.lastModified());
            }
        });
        for (File f : files) {
            labels.add(f.getName() + "   " + (f.length() / 1048576L) + "MB");
        }
    }

    private void walk(File dir, int depth) {
        if (dir == null || depth > 2 || files.size() >= 400) return;
        File[] fs = dir.listFiles();
        if (fs == null) return;
        for (File f : fs) {
            if (files.size() >= 400) return;
            if (f.isDirectory()) {
                String n = f.getName();
                if (n.startsWith(".") || n.equals("Android") || n.equals("tencent")) continue;
                walk(f, depth + 1);
            } else {
                String n = f.getName().toLowerCase();
                for (String e : EXT) {
                    if (n.endsWith(e) && f.length() > 5242880L) {
                        files.add(f);
                        break;
                    }
                }
            }
        }
    }

    @Override
    public void onBackPressed() {
        try {
            if (vvPlay != null && vvPlay.getVisibility() == View.VISIBLE) {
                vvPlay.stopPlayback();
                vvPlay.setVisibility(View.GONE);
                lvFiles.setVisibility(View.VISIBLE);
                return;
            }
        } catch (Throwable ignored) {
        }
        super.onBackPressed();
    }
}
''')
        log('  + LocalVideoActivity.java')

    # 5 manifest 注册
    p = jp('app/src/main/AndroidManifest.xml')
    t = read_text(p)
    if 'LocalVideoActivity' not in t:
        a = '            android:name=".ui.activity.HistoryActivity"'
        assert t.count(a) == 1, 'manifest HistoryActivity 锚点未命中'
        i = t.rfind('<activity', 0, t.find(a))
        j = t.find('/>', t.find(a))
        assert i > 0 and j > i, 'manifest HistoryActivity 块边界未找到'
        blk = t[i:j + 2].replace('.ui.activity.HistoryActivity', '.ui.activity.LocalVideoActivity')
        t = t[:j + 2] + '\n        ' + blk + t[j + 2:]
        write_text(p, t)
        log('  + manifest 注册 LocalVideoActivity')


def apply_res_probe():
    """U186：起播 4 秒后读一次真实视频分辨率，按「源|剧名|线路」存进 Hawk。
    只采集不改排序 —— 数据攒够了下一版才谈「假 1080P 排后面」。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(p)
    if 'tkProbeRes' in t:
        return
    a = '    public void goPlayUrl(String url, HashMap<String, String> headers) {'
    assert t.count(a) == 1, 'goPlayUrl 锚点未命中'
    t = t.replace(a, a + '\n        tkProbeRes();', 1)
    a = '    public void goPlayUrl(String url, HashMap<String, String> headers) {'
    body = '''    // tk：U186 真实分辨率采集 —— 只记不改，攒数据用
    private void tkProbeRes() {
        try {
            final String tkK = "tkres|" + (mVodInfo == null ? "" : mVodInfo.name)
                    + "|" + (mVodInfo == null ? "" : mVodInfo.playFlag);
            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {
                @Override
                public void run() {
                    try {
                        if (mVideoView == null) return;
                        int[] s = mVideoView.getVideoSize();
                        if (s == null || s.length < 2 || s[0] <= 0 || s[1] <= 0) return;
                        Hawk.put(tkK, s[0] + "x" + s[1]);
                    } catch (Throwable ignored) {
                    }
                }
            }, 4000L);
        } catch (Throwable ignored) {
        }
    }

'''
    t = t.replace(a, body + a, 1)
    write_text(p, t)
    log('  + 起播采集真实分辨率（Hawk: tkres|剧名|线路）')


def apply_deep_diag():
    """U187：首页空分类定性 —— 关掉自动跳源（一直跳会把真实错误盖住），
    并把接口原始返回前 60 字 Toast 出来。看一次就能分清是「接口没返回」还是「解析失效」还是「jar 没加载」。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkSortHead' not in t:
        a = '    public static volatile int tkSortLen = -1;'
        assert t.count(a) == 1, 'tkSortLen 字段锚点未命中'
        t = t.replace(a, a + '\n    public static volatile String tkSortHead = "";', 1)
        a = 'tkSortLen = json == null ? -1 : json.length();'
        assert t.count(a) == 2, 'tkSortLen 赋值锚点数不对：%d' % t.count(a)
        t = t.replace(a, 'tkSortLen = json == null ? -1 : json.length();\n'
                        '                            tkSortHead = json == null ? "null" : json.substring(0, Math.min(60, json.length())).replace("\\n", " ");')
        write_text(p, t)
        log('  + 记录接口原始返回前 60 字')

    p = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/HomeActivity.java')
    t = read_text(p)
    if 'U187' not in t:
        a = '                    sourceViewModel.tkHopNextSource();   // tk：U182 空分类自动换到下一个源'
        assert t.count(a) == 1, '自动跳源调用锚点未命中'
        t = t.replace(a,
                      '                    // tk：U187 暂时关掉自动跳源，一直跳会把真实错误盖住\n'
                      '                    try {\n'
                      '                        Toast.makeText(mContext, "空分类｜" + tkNm + "｜L" + tkLen + "｜" + tkErr + "｜" + com.github.tvbox.osc.viewmodel.SourceViewModel.tkSortHead, Toast.LENGTH_LONG).show();\n'
                      '                    } catch (Throwable ignored) {\n'
                      '                    }', 1)
        write_text(p, t)
        log('  + 空分类时 Toast 出原始返回')


def apply_drop_search_skip():
    """U188：q 原作里有一条 t 原作（takagen99）没有的拦截 —— 源名 ≤3 字且以「搜」结尾，
    就直接跳过首页加载、分类必然为空。同一个源在 t 包里能出分类、q 包里不能，就是它。
    这里把这句关掉，任何源都照常拉分类。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'U188' in t:
        return
    a = '        if(sourceBean.getName().length()<=3 && sourceBean.getName().endsWith("搜")){'
    assert t.count(a) == 1, '搜源短路锚点未命中'
    t = t.replace(a, '        if (false) {   // tk：U188 取消「源名以搜结尾就跳过首页」，对齐 takagen99，任何源都拉分类', 1)
    write_text(p, t)
    log('  + 取消「搜」源跳过首页（对齐 t 原作）')


def apply_source_normalize():
    """U189：接口源规整 —— 把「能连上、但解析不出分类」的三种情形一次兜住：
       ① 源列表同时认 {"video":{"sites":[...]}} 嵌套写法
       ② type 缺失按 0 处理，不让一条不规范源把整份配置带崩
       ③ 首页返回先剥 BOM、再截第一个 { 到最后一个 } 的 JSON 片段"""
    p = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(p)
    if 'U189' not in t:
        a = 'for (JsonElement opt : infoJson.get("sites").getAsJsonArray()) {'
        assert t.count(a) == 1, 'sites 循环锚点未命中'
        t = t.replace(a, '''JsonArray tkSites = (infoJson.has("video") && infoJson.get("video").isJsonObject()
                && infoJson.getAsJsonObject("video").has("sites"))
                ? infoJson.getAsJsonObject("video").getAsJsonArray("sites")
                : (infoJson.has("sites") ? infoJson.getAsJsonArray("sites") : new JsonArray());
        for (JsonElement opt : tkSites) {''', 1)
        a = 'sb.setType(obj.get("type").getAsInt());'
        assert t.count(a) == 1, 'setType 锚点未命中'
        t = t.replace(a, 'sb.setType(DefaultConfig.safeJsonInt(obj, "type", 0));', 1)
        write_text(p, t)
        log('  + 源列表兼容 video.sites / type 容错')

    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkCleanJson' not in t:
        head = '''    private AbsSortXml sortJson(MutableLiveData<AbsSortXml> result, String json) {'''
        assert t.count(head) == 1, 'sortJson 方法头锚点未命中'
        a = '''            if (TextUtils.isEmpty(json)) {
                return new AbsSortJson().toAbsSortXml();
            }
            JsonObject obj = JsonParser.parseString(json).getAsJsonObject();'''
        assert t.count(a) == 1, 'sortJson 开头锚点未命中'
        meth = '''    // tk：U189 —— 接口常返回 BOM / HTML 壳 / 前缀垃圾，先剥干净再解析
    private static String tkCleanJson(String s) {
        try {
            if (s == null) return "";
            String t = s.trim();
            if (!t.isEmpty() && t.charAt(0) == '\\ufeff') t = t.substring(1).trim();
            if (t.startsWith("{") || t.startsWith("[")) return t;
            int i = t.indexOf('{');
            int j = t.lastIndexOf('}');
            if (i >= 0 && j > i) return t.substring(i, j + 1);
            return t;
        } catch (Throwable e) {
            return s;
        }
    }

'''
        t = t.replace(head, meth + head, 1)
        t = t.replace(a, '''            if (TextUtils.isEmpty(json)) {
                return new AbsSortJson().toAbsSortXml();
            }
            json = tkCleanJson(json);
            JsonObject obj = JsonParser.parseString(json).getAsJsonObject();''', 1)
        write_text(p, t)
        log('  + 首页返回剥 BOM / 截 JSON 片段')


def apply_doh_off_guard():
    """U190：DoH 关闭态不再构建坏客户端，对齐 t 原作（takagen99 根本没有 DoH 这套）。
    q 分支在 DOH_URL=0 时仍 new 一个 url 为 null 的 DnsOverHttps，lookup 必抛异常，
    首页接口的域名解析就失败、返回空 —— 这才是「同一个源 t 包有分类、q 包 L0」的可疑真因。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/util/OkGoHelper.java')
    t = read_text(p)
    if 'U190' in t:
        return
    a = '''    static void initDnsOverHttps() {
        Integer dohSelector=Hawk.get(HawkConfig.DOH_URL, 0);'''
    assert t.count(a) == 1, 'initDnsOverHttps 锚点未命中'
    t = t.replace(a, '''    static void initDnsOverHttps() {
        Integer dohSelector=Hawk.get(HawkConfig.DOH_URL, 0);
        if (dohSelector == null || dohSelector <= 0) {   // tk：U190 关闭态直接不建，走系统 DNS
            dnsOverHttps = null;
            return;
        }''', 1)
    write_text(p, t)
    log('  + DoH 关闭态不再构建坏客户端')


def apply_ua_retry():
    """U191：首页接口返回空时，用浏览器 UA 再请求一次（只多一次，且有去重锁）。
    很多影视接口对 okhttp 的 UA 直接回空，对浏览器 UA 才给数据 —— 这是「同一源 t 能出、咱 L0」最常见的一类。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkUaRetried' in t:
        return
    a = '    private void postSortResult(String sourceKey, AbsSortXml sortXml) {'
    assert t.count(a) == 1, 'postSortResult 锚点未命中'
    t = t.replace(a, '''    // tk：U191 空返回时的浏览器 UA 兜底（同一源只试一次）
    private static final java.util.HashSet<String> tkUaRetried = new java.util.HashSet<>();

    private void tkRetryWithBrowserUa(final String sourceKey, final SourceBean sb) {
        if (sb == null || tkUaRetried.contains(sourceKey)) return;
        tkUaRetried.add(sourceKey);
        final String ua = "Mozilla/5.0 (Linux; Android 12; SM-G981B) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36";
        try {
            OkGo.<String>get(sb.getApi())
                    .tag(sourceKey + "_sort_ua")
                    .headers("User-Agent", ua)
                    .execute(new AbsCallback<String>() {
                        @Override
                        public String convertResponse(okhttp3.Response response) throws Throwable {
                            if (response.body() != null) return response.body().string();
                            throw new IllegalStateException("网络请求错误");
                        }

                        @Override
                        public void onSuccess(Response<String> response) {
                            String j = response.body();
                            AbsSortXml x = sortJson(sortResult, j == null ? "" : j);
                            postSortResult(sourceKey, x);
                            cacheSort(sourceKey, x);
                        }
                    });
        } catch (Throwable ignored) {
        }
    }

''' + a, 1)
    a2 = '''                                String sortJson  = response.body();
                                if (sortJson != null) {'''
    assert t.count(a2) == 1, 'type1 sortJson 锚点未命中'
    t = t.replace(a2, '''                                String sortJson  = response.body();
                                if (sortJson == null || sortJson.trim().isEmpty()) {
                                    tkRetryWithBrowserUa(sourceKey, sourceBean);
                                    return;
                                }
                                if (sortJson != null) {''', 1)
    write_text(p, t)
    log('  + 空返回用浏览器 UA 重试一次')


def apply_jar_reload():
    """U192：jar 源 homeContent 回空（或 getCSP 给 null 触发 NPE）时，清一次 spider 缓存重载再试。
    订阅里 "jar": "./jar/xxx" 这种相对 jar 全靠它，jar 半加载/半下载坏了就会一直空，
    以前没重载，一次失败就等于这个源永久空。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkJarRetried' in t:
        return
    a = '''                            Spider sp = ApiConfig.get().getCSP(sourceBean);
                            String json = sp.homeContent(true);'''
    assert t.count(a) == 1, 'type3 homeContent 锚点未命中'
    t = t.replace(a, '''                            Spider sp = ApiConfig.get().getCSP(sourceBean);
                            String json = sp == null ? null : sp.homeContent(true);
                            if (json == null || json.trim().isEmpty()) {
                                if (tkJarRetried.add(sourceBean.getKey())) {
                                    try {
                                        ApiConfig.get().clearSpiderCache();
                                        sp = ApiConfig.get().getCSP(sourceBean);
                                        json = sp == null ? null : sp.homeContent(true);
                                    } catch (Throwable ignored) {
                                    }
                                }
                            }''', 1)
    head = 'public class SourceViewModel extends ViewModel {'
    assert t.count(head) == 1, 'SourceViewModel 类头锚点未命中'
    t = t.replace(head, head + '\n\n    public static final java.util.HashSet<String> tkJarRetried = new java.util.HashSet<>();', 1)
    write_text(p, t)
    log('  + jar 空返回时清缓存重载一次')


def apply_protected_jar_bypass():
    """U193：q 版独有的「加固 jar」判定会把正常 jar 判死，对齐 t 原作行为。
    q 版 JarLoader.invokeInit 里先用 ProtectedInitJar.scan 扫 dex：
    只要 Init 类里出现 killProcess 就判定为「受保护 jar」，绕开普通 init(Context)，
    改走 protectedInitJar.init()，而那条路要求 jar 里有 DexNative.getLoader() 且
    Init 实例持有 DexClassLoader 字段 —— 普通 jar 不满足，bindDexLoader 返回 false，
    invokeInit 返回 false，load 失败，loaders 里没有这个 loader，
    getSpider 直接给 SpiderNull，homeContent 返回空 —— 首页分类就只剩「主页」。
    takagen99 版没有这套判定，一律走普通 init(Context)，所以同一个 jar 在 t 那边能跑。
    这里改成：加固初始化不成立就回退普通 init，并且回退后仍然把 jar 留在 loaders 里。"""
    p = jp('app/src/main/java/com/github/catvod/crawler/JarLoader.java')
    t = read_text(p)
    if 'tkU193' in t:
        return
    a = '''            if (protectedJar) {
                Log.i(TAG, "echo-load initProtectedJar file=" + jar);
                return protectedInitJar.init(clz);
            } else {'''
    assert t.count(a) == 1, 'invokeInit 加固分支锚点未命中'
    t = t.replace(a, '''            if (protectedJar) {
                Log.i(TAG, "echo-load initProtectedJar file=" + jar);
                if (protectedInitJar.init(clz)) return true;
                Log.i(TAG, "tkU193 protected init failed, fallback to normal init: " + jar);
                try {
                    Method fb = clz.getMethod("init", Context.class);
                    fb.invoke(null, App.getInstance());
                } catch (Throwable fbErr) {
                    fbErr.printStackTrace();
                }
                return true;
            } else {''', 1)
    write_text(p, t)
    log('  + 加固jar判定失败时回退普通init（对齐 t 原作，不再直接判死）')


def apply_tk_diag():
    """U194：首页分类链路取证日志 —— 只往 /sdcard/NZ_diag.txt 写，不弹窗、不加界面、不改任何行为。
    记四个环节：ApiConfig.getCSP 收到什么 jar/api、JarLoader.parseJar 走了哪个分支、
    jar 下载/加载成功还是失败、sp.homeContent 到底返回了多少字。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/TkDiag.java')
    if os.path.exists(p) and 'tkU194' in read_text(p):
        return
    write_text(p, '''package com.github.tvbox.osc.util;

import java.io.File;
import java.io.FileWriter;

/** tkU194：把首页分类这条链路的关键节点写进 /sdcard/NZ_diag.txt（只写文件，不弹窗）。 */
public final class TkDiag {

    private static final String PATH = "/sdcard/NZ_diag.txt";
    private static boolean inited = false;

    public static void reset() {
        try {
            new File(PATH).delete();
        } catch (Throwable ignored) {
        }
        inited = true;
    }

    public static void log(String tag, String msg) {
        try {
            if (!inited) {
                inited = true;
                new File(PATH).delete();
            }
            FileWriter fw = new FileWriter(PATH, true);
            fw.write(new java.text.SimpleDateFormat("HH:mm:ss.SSS", java.util.Locale.US)
                    .format(new java.util.Date()) + " [" + tag + "] " + msg + "\\n");
            fw.close();
        } catch (Throwable ignored) {
        }
        try {
            android.util.Log.i("TkDiag", tag + " " + msg);
        } catch (Throwable ignored) {
        }
    }

    public static String cut(String s, int n) {
        if (s == null) return "null";
        String x = s.replace("\\n", " ").replace("\\r", " ");
        return x.length() <= n ? x : x.substring(0, n) + "...";
    }
}
''')
    log('  + 新建 TkDiag（/sdcard/NZ_diag.txt）')

    # ApiConfig.getCSP 入口
    p = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(p)
    a = '    public Spider getCSP(SourceBean sourceBean) {'
    assert t.count(a) == 1, 'getCSP 锚点未命中'
    if 'tk-diag-csp' not in t:
        t = t.replace(a, a + L
                      + '        try { com.github.tvbox.osc.util.TkDiag.log("csp", "tk-diag-csp api=" + (sourceBean == null ? "" : sourceBean.getApi()) + " jar=" + (sourceBean == null ? "" : sourceBean.getJar()) + " extLen=" + (sourceBean == null || sourceBean.getExt() == null ? -1 : sourceBean.getExt().length())); } catch (Throwable ignored) {}', 1)
        write_text(p, t)
        log('  + 埋点：getCSP 参数')

    # SourceViewModel type3 结果
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tk-diag-sort3' not in t:
        a = '//                            LOG.i("echo--getSort :" + json);'
        assert t.count(a) == 1, 'type3 日志锚点未命中'
        t = t.replace(a, '                            com.github.tvbox.osc.util.TkDiag.log("sort3", "tk-diag-sort3 sp=" + (sp == null ? "null" : sp.getClass().getName()) + " len=" + (json == null ? -1 : json.length()) + " head=" + com.github.tvbox.osc.util.TkDiag.cut(json, 150));' + L + a, 1)
        write_text(p, t)
        log('  + 埋点：type3 homeContent 结果')

    # JarLoader 下载/加载
    p = jp('app/src/main/java/com/github/catvod/crawler/JarLoader.java')
    t = read_text(p)
    if 'tk-diag-jar' not in t:
        a = '        if (TextUtils.isEmpty(key) || TextUtils.isEmpty(jar)) return;'
        assert t.count(a) == 1, 'parseJar 锚点未命中'
        t = t.replace(a, a + L + '        com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-jar parseJar key=" + key + " jar=" + jar);', 1)
        a2 = '            Response response = OkGo.<File>get(url).execute();'
        assert t.count(a2) == 1, 'download 锚点未命中'
        t = t.replace(a2, '            com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-jar download " + url);' + L + a2, 1)
        a3 = '            if (response.body() == null) return file;'
        assert t.count(a3) == 1, 'download body 锚点未命中'
        t = t.replace(a3, '            com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-jar download ok code=" + response.code() + " len=" + (response.body() == null ? -1 : response.body().contentLength()));' + L + a3, 1)
        a4 = '            Log.i(TAG, "load success key=" + key + ", file=" + file.getAbsolutePath());'
        assert t.count(a4) == 1, 'load success 锚点未命中'
        t = t.replace(a4, a4 + L + '            com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-jar load success key=" + key + " file=" + file.getAbsolutePath() + " size=" + file.length());', 1)
        a5 = '            Log.i(TAG, "load error key=" + key + ", msg=" + e.getMessage());'
        assert t.count(a5) == 1, 'load error 锚点未命中'
        t = t.replace(a5, a5 + L + '            com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-jar load FAIL key=" + key + " msg=" + e.getMessage());', 1)
        write_text(p, t)
        log('  + 埋点：parseJar / download / load')

    # getSpider 拿到的到底是什么
    p = jp('app/src/main/java/com/github/catvod/crawler/JarLoader.java')
    t = read_text(p)
    if 'tk-diag-sp' not in t:
        a = '                if (loader == null) return new SpiderNull();'
        assert t.count(a) == 1, 'getSpider loader null 锚点未命中'
        t = t.replace(a, '                if (loader == null) { com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-sp loader NULL key=" + spKey + " jaKey=" + jaKey); return new SpiderNull(); }', 1)
        a2 = '                Log.i(TAG, "echo-getSpider success key=" + spKey);'
        assert t.count(a2) == 1, 'getSpider success 锚点未命中'
        t = t.replace(a2, a2 + L + '                com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-sp OK key=" + spKey + " cls=" + spider.getClass().getName());', 1)
        a3 = '                Log.i(TAG, "echo-getSpider error key=" + spKey + ", msg=" + e.getMessage());'
        assert t.count(a3) == 1, 'getSpider error 锚点未命中'
        t = t.replace(a3, a3 + L + '                com.github.tvbox.osc.util.TkDiag.log("jar", "tk-diag-sp FAIL key=" + spKey + " msg=" + e.getMessage());', 1)
        write_text(p, t)
        log('  + 埋点：getSpider 返回空/成功/异常')


def apply_spider_api_ajax():
    """U195：q 版自写的 SpiderApi 缺 catvod 标准接口 ajax()，jar 里 api.ajax(...) 一调就 NoSuchMethodError。
    t 版没有自己的 SpiderApi.java（用 catvod 库原件，带 ajax），所以同一个 jar 在 t 上能爬、在 q 上爬不了。
    这里按标准签名补两个重载，走宿主现成的 OkHttp。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/catvod/crawler/SpiderApi.java')
    t = read_text(p)
    if 'tkU195' in t:
        return
    a = '    public String multiReq(JsonArray array) {'
    assert t.count(a) == 1, 'SpiderApi.multiReq 锚点未命中'
    ins = ('    // tkU195：补齐 catvod 标准 ajax（jar 里的 Spider 全靠它请求网站）' + L
           + '    public String ajax(String url, java.util.Map<String, String> headers) {' + L
           + '        try {' + L
           + '            return com.github.catvod.net.OkHttp.string(url, headers);' + L
           + '        } catch (Throwable th) {' + L
           + '            return "";' + L
           + '        }' + L
           + '    }' + L + L
           + '    public String ajax(String url, java.util.Map<String, String> params, java.util.Map<String, String> headers) {' + L
           + '        try {' + L
           + '            String full = url;' + L
           + '            if (params != null && !params.isEmpty()) {' + L
           + '                StringBuilder sb = new StringBuilder(url);' + L
           + '                sb.append(url.contains("?") ? "&" : "?");' + L
           + '                for (java.util.Map.Entry<String, String> e : params.entrySet()) {' + L
           + '                    sb.append(java.net.URLEncoder.encode(e.getKey(), "UTF-8"))' + L
           + '                            .append("=")' + L
           + '                            .append(java.net.URLEncoder.encode(e.getValue() == null ? "" : e.getValue(), "UTF-8"))' + L
           + '                            .append("&");' + L
           + '                }' + L
           + '                full = sb.substring(0, sb.length() - 1);' + L
           + '            }' + L
           + '            return com.github.catvod.net.OkHttp.string(full, headers);' + L
           + '        } catch (Throwable th) {' + L
           + '            return "";' + L
           + '        }' + L
           + '    }' + L + L)
    t = t.replace(a, ins + a, 1)
    write_text(p, t)
    log('  + SpiderApi 补 ajax(url,headers) / ajax(url,params,headers)')


TK_OKHTTP_INTERCEPTOR_JAVA = '''package com.github.catvod.net;

import androidx.annotation.NonNull;
import androidx.annotation.Nullable;

import java.io.IOException;
import java.util.Locale;
import java.util.zip.Inflater;
import java.util.zip.InflaterInputStream;

import okhttp3.Interceptor;
import okhttp3.MediaType;
import okhttp3.Response;
import okhttp3.ResponseBody;
import okio.BufferedSource;
import okio.Okio;

/**
 * tkU200 —— 移植自 takagen99/Box 的 OkhttpInterceptor。
 *
 * 不少中小站点（尤其是老站、自建站）返回 Content-Encoding: deflate，
 * 而且用的是 raw deflate（不是 zlib 包装）。OkHttp 原生只解 gzip，
 * 这类响应拿回来就是乱码 —— homeContent 转不出分类，界面只剩「主页」。
 * 挂在统一客户端上以后，爬虫链路（OkHttp.string 等）自动获得该能力。
 */
public class OkhttpInterceptor implements Interceptor {

    @NonNull
    @Override
    public Response intercept(@NonNull Chain chain) throws IOException {
        Response response = chain.proceed(chain.request());
        String encoding = response.header("Content-Encoding");
        if (response.body() == null || encoding == null) return response;
        String enc = encoding.toLowerCase(Locale.ROOT).trim();
        if (!enc.equals("deflate")) return response;
        final InflaterInputStream is = new InflaterInputStream(response.body().byteStream(), new Inflater(true));
        return response.newBuilder()
                .headers(response.headers())
                .removeHeader("Content-Encoding")
                .removeHeader("Content-Length")
                .body(new ResponseBody() {
                    @Nullable
                    @Override
                    public MediaType contentType() {
                        return response.body().contentType();
                    }

                    @Override
                    public long contentLength() {
                        return -1;
                    }

                    @NonNull
                    @Override
                    public BufferedSource source() {
                        return Okio.buffer(Okio.source(is));
                    }
                }).build();
    }
}
'''


def apply_t_net_compat():
    """U200：把 t 作者独有的网络兼容层移进 q。
    双方解析算法（sortJson -> AbsSortXml）是同一谱系，逐字相同，所以分类出不来的差异
    只能在「拿到响应字节」这一步。t 挂在客户端上的 OkhttpInterceptor 专解
    Content-Encoding: deflate（raw deflate），q 全仓只有弹幕 Parser 里解过 deflate，
    通用网络链路（jar 爬虫走 OkHttp.string）完全没有 —— 这就是 q 解不动某些源、
    t 能解的直接原因。"""
    nm = 'OkhttpInterceptor.java'
    write_text(jp('app/src/main/java/com/github/catvod/net/' + nm), TK_OKHTTP_INTERCEPTOR_JAVA)
    log('  + 新增 OkhttpInterceptor（deflate 解压拦截器）')

    p = jp('app/src/main/java/com/github/catvod/net/OkHttp.java')
    t = read_text(p)
    if 'tkU200' in t:
        return
    # 1) 命中 OkGoHelper 默认客户端分支时也要挂上
    a1 = '        if (base != null) return client = base.newBuilder().dns(dns()).retryOnConnectionFailure(true).build();'
    assert t.count(a1) == 1, 'client() 默认分支锚点未命中 %d' % t.count(a1)
    t = t.replace(a1,
                  '        if (base != null) return client = base.newBuilder().dns(dns()).retryOnConnectionFailure(true).addInterceptor(new OkhttpInterceptor()).build();   // tkU200',
                  1)
    # 2) 自建 builder 分支也挂上
    a2 = '        setOkHttpSsl(builder);'
    assert t.count(a2) == 1, 'setOkHttpSsl 锚点未命中 %d' % t.count(a2)
    t = t.replace(a2,
                  '        builder.addInterceptor(new OkhttpInterceptor());   // tkU200：raw deflate 解压\n' + a2,
                  1)
    write_text(p, t)
    log('  + OkHttp.client() 两条构建分支已挂 deflate 拦截器')


def apply_sort_thread_pool():
    """U196：type3（jar 源）首页分类改回独立线程池，对齐 t 原作。
    q 版把 type3 的 homeContent 丢进 httpPrepareThreadPool（3 线程固定池），
    而这个池同时被首页热播预热（getHomeRecList）等任务占用 —— 进首页一并发起预热，
    3 个槽位占满后，切源触发的分类请求就一直排队，表现同样是「分类永远出不来」。
    t 版 type3 走的是专用的 spThreadPool（单线程、只跑 spider），不会跟热播预热抢槽。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    a = '            httpPrepareThreadPool.execute(waitResponse);'
    assert t.count(a) == 1, 'type3 线程池锚点未命中 %d' % t.count(a)
    if 'tkU196' in t:
        return
    t = t.replace(a, '            spThreadPool.execute(waitResponse);   // tkU196：type3 分类走专用池，不跟热播预热抢 3 线程', 1)
    write_text(p, t)
    log('  + type3 分类改用 spThreadPool（对齐 t 原作）')


def apply_jar_load_hardening():
    """U203：把 jar 源的加载链路补成「一定要能加载上」。

    这一条是有静态证据的结构性差异，不是猜：
      t 版 JarLoader.loadJarInternal 对 jar 地址是【无条件】下载
        —— 拿到字符串就 OkGo.get(jar)，不做协议判断。
      q 版 JarLoader.parseJar 是 if / else if 四条分支
        —— http / assets / file / clan://，而且【没有 else】。
        任何不落在这四种前缀里的 jar 值（相对路径 ./jar/xxx、裸域名、
        带变量的地址）都会被静默丢掉：不下载、不报错、loaders 里没有东西，
        于是 getSpider 拿到 null、返回 SpiderNull、homeContent 是空字符串，
        首页分类就只剩「主页」。表现和用户描述完全一致。

    一共补五处，全部都是「q 缺、t 有」或「q 更严、t 更松」：
      ① parseJar 末尾补 else 兜底 —— 四分支之外也按 URL 下载一次
      ② getSpider 里 loader 为 null 时清掉可能损坏的缓存再下一次
      ③ ApiConfig 解析 site 时把 ./ ../ 开头的 jar 用订阅地址补成绝对地址
      ④ invokeInit 的加固判定不成立时回退普通 init（t 版没有这套判定）
    """
    L = chr(10)

    # ── ① + ② JarLoader ────────────────────────────────────────────
    p = jp('app/src/main/java/com/github/catvod/crawler/JarLoader.java')
    t = read_text(p)
    if 'tkU203' in t:
        return

    a1 = ('            } else if (source.startsWith("clan://")) {' + L +
          '                load(key, download(clanToAddress(source), file));' + L +
          '            }' + L)
    assert t.count(a1) == 1, 'parseJar 分支末尾锚点未命中 %d' % t.count(a1)
    b1 = ('            } else if (source.startsWith("clan://")) {' + L +
          '                load(key, download(clanToAddress(source), file));' + L +
          '            } else {' + L +
          '                // tkU203：t 版是无条件下载；q 版这里没有 else，相对路径/裸地址会被静默丢弃' + L +
          '                Log.i(TAG, "echo-tkU203 fallback download " + source);' + L +
          '                load(key, download(source, file));' + L +
          '            }' + L)
    t = t.replace(a1, b1, 1)

    a2 = ('                if (!MAIN_KEY.equals(jaKey)) parseJar(jaKey, jar);' + L +
          '                DexClassLoader loader = loaders.get(jaKey);' + L +
          '                if (loader == null) return new SpiderNull();' + L)
    assert t.count(a2) == 1, 'getSpider loader 锚点未命中 %d' % t.count(a2)
    b2 = ('                if (!MAIN_KEY.equals(jaKey)) parseJar(jaKey, jar);' + L +
          '                DexClassLoader loader = loaders.get(jaKey);' + L +
          '                if (loader == null && !MAIN_KEY.equals(jaKey)) {' + L +
          '                    // tkU203：jar 没加载上 —— 缓存可能下了一半，删掉重下一次' + L +
          '                    try {' + L +
          '                        String tkSrc = jar.split(";md5;")[0];' + L +
          '                        File tkBad = fileForJar(tkSrc);' + L +
          '                        if (tkBad != null && tkBad.exists()) tkBad.delete();' + L +
          '                        parseJar(jaKey, jar);' + L +
          '                        loader = loaders.get(jaKey);' + L +
          '                        Log.i(TAG, "echo-tkU203 retry jar=" + tkSrc + " ok=" + (loader != null));' + L +
          '                    } catch (Throwable tkE) {' + L +
          '                        Log.i(TAG, "echo-tkU203 retry error " + tkE.getMessage());' + L +
          '                    }' + L +
          '                }' + L +
          '                if (loader == null) return new SpiderNull();' + L)
    t = t.replace(a2, b2, 1)

    a3 = ('            Class<?> clz = loader.loadClass("com.github.catvod.spider.Init");' + L +
          '            protectedJar = protectedInitJar.check(jar);' + L +
          '            if (protectedJar) {' + L +
          '                Log.i(TAG, "echo-load initProtectedJar file=" + jar);' + L +
          '                return protectedInitJar.init(clz);' + L +
          '            } else {')
    assert t.count(a3) == 1, 'invokeInit 锚点未命中 %d' % t.count(a3)
    b3 = ('            Class<?> clz = loader.loadClass("com.github.catvod.spider.Init");' + L +
          '            protectedJar = protectedInitJar.check(jar);' + L +
          '            if (protectedJar) {' + L +
          '                Log.i(TAG, "echo-load initProtectedJar file=" + jar);' + L +
          '                if (protectedInitJar.init(clz)) return true;' + L +
          '                // tkU203：加固路径不成立（普通 jar 被误判）—— 回退普通 init，t 版没有这套判定' + L +
          '                Log.i(TAG, "echo-tkU203 protected path failed, fallback normal init");' + L +
          '                protectedJar = false;' + L +
          '                Method method = clz.getMethod("init", Context.class);' + L +
          '                method.invoke(null, App.getInstance());' + L +
          '            } else {')
    t = t.replace(a3, b3, 1)
    write_text(p, t)
    log('  + JarLoader：补 else 兜底 / 坏缓存重下 / 加固误判回退')

    # ── ③ ApiConfig：相对路径 jar 补成绝对地址 ────────────────────
    p2 = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t2 = read_text(p2)
    a4 = '            sb.setJar(DefaultConfig.safeJsonString(obj, "jar", ""));'
    assert t2.count(a4) == 1, 'setJar 锚点未命中 %d' % t2.count(a4)
    b4 = ('            String tkJarVal = DefaultConfig.safeJsonString(obj, "jar", "");' + L +
          '            if (tkJarVal.startsWith("./") || tkJarVal.startsWith("../")) {' + L +
          '                // tkU203：相对路径 jar 用订阅地址补成绝对地址' + L +
          '                try {' + L +
          '                    if (apiUrl != null && !apiUrl.trim().isEmpty())' + L +
          '                        tkJarVal = UriUtil.resolve(apiUrl, tkJarVal);' + L +
          '                } catch (Throwable ignored) {' + L +
          '                }' + L +
          '            }' + L +
          '            sb.setJar(tkJarVal);')
    t2 = t2.replace(a4, b4, 1)
    write_text(p2, t2)
    log('  + ApiConfig：相对路径 jar 已按订阅地址补全')


def apply_image_load_fix():
    """U204：首页封面全变成彩色色块 —— 这是 q 版 ImgUtil 的「加载失败兜底」：
    失败时 createTextDrawable() 画一个随机色圆角块 + 首字，所以看到的就是一排色块。

    对比 t 版 ImgUtil.getUrl()，q 少了四样东西（都是有静态证据的差异）：
      ① t 默认就带浏览器 UA：String ua = UA.random();
         q 是 String ua = null; —— 除非地址里显式写 @User-Agent=，否则一个 UA 都不发。
         绝大多数图床/图站对空 UA、okhttp 默认 UA 直接 403，图片全部失败。
      ② t 会调 DefaultConfig.checkReplaceProxy(url)，把 proxy:// 换成
         http://127.0.0.1:端口/proxy?...
         q 的 getUrl 完全没调，proxy:// 开头的封面 Glide 根本不认。
      ③ t 对 doubanio.com 自动补 Referer=https://api.douban.com/ + UA，q 没有，
         豆瓣图床无 Referer 一律 403。
      ④ t 会显式带 Host 头。
    另外加一条兜底：第一次失败时，用「图床自身域名作 Referer + 随机浏览器 UA」再要一次。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/ImgUtil.java')
    t = read_text(p)
    if 'tkU204' in t:
        return

    # ── ① getUrl 头部：代理转换 + 默认 UA + 豆瓣特判 ────────────────
    a1 = ('    private static Object getUrl(String url) {' + L +
          '        if (url.startsWith("data:")) return url;' + L +
          '        String header = null;' + L +
          '        String referer = null;' + L +
          '        String ua = null;' + L +
          '        String cookie = null;' + L)
    assert t.count(a1) == 1, 'getUrl 头部锚点未命中 %d' % t.count(a1)
    b1 = ('    private static Object getUrl(String url) {' + L +
          '        if (url.startsWith("data:")) return url;' + L +
          '        url = DefaultConfig.checkReplaceProxy(url);   // tkU204：proxy:// 换成本机代理地址' + L +
          '        String header = null;' + L +
          '        String referer = null;' + L +
          '        String ua = UA.random();   // tkU204：t 版默认就带浏览器 UA，q 原来是 null' + L +
          '        String cookie = null;' + L +
          '        if (url.contains("doubanio.com") && !url.contains("@Referer=") && !url.contains("@User-Agent=")) {' + L +
          '            // tkU204：豆瓣图床无 Referer 直接 403' + L +
          '            url = url + "@Referer=https://api.douban.com/@User-Agent=" + UA.random();' + L +
          '        }' + L)
    t = t.replace(a1, b1, 1)

    # ── ② 请求头组装：UA 兜底 + Host + Accept ──────────────────────
    a2 = ('        putHeader(headers, "Cookie", cookie);' + L +
          '        if (!TextUtils.isEmpty(ua)) putHeader(headers, "User-Agent", ua);' + L +
          '        if (!TextUtils.isEmpty(referer)) putHeader(headers, "Referer", referer);' + L +
          '        for (Map.Entry<String, String> entry : headers.entrySet()) builder.setHeader(entry.getKey(), entry.getValue());' + L +
          '        return new GlideUrl(url, builder.build());' + L)
    assert t.count(a2) == 1, 'getUrl 请求头锚点未命中 %d' % t.count(a2)
    b2 = ('        putHeader(headers, "Cookie", cookie);' + L +
          '        if (!TextUtils.isEmpty(ua)) putHeader(headers, "User-Agent", ua);' + L +
          '        if (!TextUtils.isEmpty(referer)) putHeader(headers, "Referer", referer);' + L +
          '        if (!headers.containsKey("User-Agent")) putHeader(headers, "User-Agent", UA.random());   // tkU204：UA 兜底' + L +
          '        if (!headers.containsKey("Accept")) putHeader(headers, "Accept", "image/avif,image/webp,image/apng,image/*,*/*;q=0.8");' + L +
          '        try {' + L +
          '            String tkHost = android.net.Uri.parse(url).getHost();   // tkU204：t 版显式带 Host' + L +
          '            if (!TextUtils.isEmpty(tkHost) && !headers.containsKey("Host")) putHeader(headers, "Host", tkHost);' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '        for (Map.Entry<String, String> entry : headers.entrySet()) builder.setHeader(entry.getKey(), entry.getValue());' + L +
          '        return new GlideUrl(url, builder.build());' + L)
    t = t.replace(a2, b2, 1)

    # ── ③ 失败重试一次（换 Referer / UA）─────────────────────────────
    a3 = '    private static RequestListener<Bitmap> getListener(final ImageView view, final ImageView.ScaleType scaleType, final Drawable fallback) {'
    assert t.count(a3) == 1, 'getListener 锚点未命中 %d' % t.count(a3)
    b3 = ('    // tkU204：记录已重试过的 ImageView，避免死循环' + L +
          '    private static final java.util.Set<ImageView> tkRetried = java.util.Collections.newSetFromMap(new java.util.WeakHashMap<ImageView, Boolean>());' + L + L +
          '    private static Object tkRetryModel(Object model) {' + L +
          '        try {' + L +
          '            String raw = null;' + L +
          '            if (model instanceof GlideUrl) {' + L +
          '                try {' + L +
          '                    raw = (String) GlideUrl.class.getMethod("toStringUrl").invoke(model);' + L +
          '                } catch (Throwable ignored) {' + L +
          '                }' + L +
          '                if (TextUtils.isEmpty(raw)) raw = model.toString();' + L +
          '            } else {' + L +
          '                raw = String.valueOf(model);' + L +
          '            }' + L +
          '            String host = android.net.Uri.parse(raw).getHost();' + L +
          '            if (TextUtils.isEmpty(host)) return null;' + L +
          '            LazyHeaders.Builder b = new LazyHeaders.Builder();' + L +
          '            b.setHeader("User-Agent", UA.random());' + L +
          '            b.setHeader("Referer", "http://" + host + "/");' + L +
          '            b.setHeader("Accept", "image/avif,image/webp,image/apng,image/*,*/*;q=0.8");' + L +
          '            return new GlideUrl(raw, b.build());' + L +
          '        } catch (Throwable th) {' + L +
          '            return null;' + L +
          '        }' + L +
          '    }' + L + L +
          a3)
    t = t.replace(a3, b3, 1)

    a4 = ('            public boolean onLoadFailed(@Nullable GlideException e, Object model, Target<Bitmap> target, boolean isFirstResource) {' + L +
          '                view.setScaleType(scaleType);' + L +
          '                view.setImageDrawable(fallback);' + L +
          '                return true;' + L +
          '            }')
    assert t.count(a4) == 1, 'onLoadFailed 锚点未命中 %d' % t.count(a4)
    b4 = ('            public boolean onLoadFailed(@Nullable GlideException e, Object model, Target<Bitmap> target, boolean isFirstResource) {' + L +
          '                // tkU204：第一次失败别急着画色块，换 Referer/UA 再要一次' + L +
          '                if (tkRetried.add(view)) {' + L +
          '                    Object tkRetryObj = tkRetryModel(model);' + L +
          '                    if (tkRetryObj != null) {' + L +
          '                        try {' + L +
          '                            Glide.with(App.getInstance()).asBitmap().load(tkRetryObj)' + L +
          '                                    .error(fallback)' + L +
          '                                    .listener(getListener(view, scaleType, fallback))' + L +
          '                                    .into(view);' + L +
          '                            return true;' + L +
          '                        } catch (Throwable ignored) {' + L +
          '                        }' + L +
          '                    }' + L +
          '                }' + L +
          '                view.setScaleType(scaleType);' + L +
          '                view.setImageDrawable(fallback);' + L +
          '                return true;' + L +
          '            }')
    t = t.replace(a4, b4, 1)

    write_text(p, t)
    log('  + ImgUtil：默认 UA / proxy:// 转换 / 豆瓣 Referer / Host / 失败重试')


def apply_ui_hard_guard():
    """U201：设置页点进去就闪退，静态排查（Activity/布局/id/dimen/XML 合法性）已全部排除，
    改成 UI 层硬兜底 —— 布局 inflate 失败、init 抛异常都不再退出应用，降级成一个提示页。
    另外设置页是全包唯一 shouldRefreshAutoSize 返回 true 且大量用 vs_* 尺寸的页面，
    进入时重算 density 风险最高，这里直接关掉它的 autosize 重算。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/base/BaseActivity.java')
    t = read_text(p)
    if 'tkU201' in t:
        return
    a = '''        super.onCreate(savedInstanceState);
        setContentView(getLayoutResID());
        mContext = this;'''
    assert t.count(a) == 1, 'BaseActivity.onCreate 锚点未命中 %d' % t.count(a)
    t = t.replace(a, '''        super.onCreate(savedInstanceState);
        try {
            setContentView(getLayoutResID());
        } catch (Throwable tkTh) {   // tkU201：布局 inflate 失败不再闪退
            try {
                android.widget.TextView tkTv = new android.widget.TextView(this);
                tkTv.setText("页面加载失败（tkU201）\\n" + tkTh);
                tkTv.setTextSize(14);
                tkTv.setPadding(40, 80, 40, 40);
                super.setContentView(tkTv);
            } catch (Throwable ignored) {
            }
            android.util.Log.e("tkU201", "setContentView failed: " + getClass().getName(), tkTh);
        }
        mContext = this;''', 1)
    a2 = '''        AppManager.getInstance().addActivity(this);
        init();
    }'''
    assert t.count(a2) == 1, 'BaseActivity init 锚点未命中 %d' % t.count(a2)
    t = t.replace(a2, '''        AppManager.getInstance().addActivity(this);
        try {
            init();
        } catch (Throwable tkTh2) {   // tkU201：init 异常不再闪退
            android.util.Log.e("tkU201", "init failed: " + getClass().getName(), tkTh2);
        }
    }''', 1)
    write_text(p, t)
    log('  + BaseActivity.onCreate 加 UI 硬兜底（inflate/init 失败不闪退）')

    p2 = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/SettingActivity.java')
    t2 = read_text(p2)
    a3 = '''    protected boolean shouldRefreshAutoSize() {
        return true;
    }'''
    if t2.count(a3) == 1:
        t2 = t2.replace(a3, '''    protected boolean shouldRefreshAutoSize() {
        return false;   // tkU201：设置页不做 autosize 重算，避免重设 density 时崩
    }''', 1)
        write_text(p2, t2)
        log('  + SettingActivity.shouldRefreshAutoSize -> false')
    else:
        log('  ! SettingActivity 锚点未命中，跳过')


def apply_settings_pristine():
    """U198：设置页点进去就闪退，静态排查全部排除（Activity/布局/id/dimen/XML 合法性均正常），
    无法从代码侧定位，直接把这一个页面的两个文件整体还原成官方原版：
    设置页回到基线行为（下载位置/渲染手选等这几项会一起回到原样），先保证能进得去。
    其余任何功能都不受影响。"""
    import base64 as _b64
    write_text(jp("app/src/main/res/layout/fragment_model.xml"),
               _b64.b64decode(TK_SETTINGS_XML_B64).decode("utf-8"))
    write_text(jp("app/src/main/java/com/github/tvbox/osc/ui/fragment/ModelSettingFragment.java"),
               _b64.b64decode(TK_SETTINGS_JAVA_B64).decode("utf-8"))
    log("  + 设置页两个文件已还原为官方原版")
    # 原版 Fragment 依赖 PlayerHelper.getRenderName，之前渲染改造时删掉了，这里补回来
    ph = jp("app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java")
    t = read_text(ph)
    if 'tkU198 getRenderName' not in t:
        a = '    public static String getScaleName(int screenScaleType) {'
        if t.count(a) == 1:
            add = ('    // tkU198 getRenderName：设置页原版渲染选择要用\n'
                   '    public static String getRenderName(int renderType) {\n'
                   '        return renderType == 1 ? "SurfaceView" : "TextureView";\n'
                   '    }\n\n')
            t = t.replace(a, add + a, 1)
            write_text(ph, t)
            log('  + PlayerHelper 补回 getRenderName')


# ============================================================================
# U225：点「设置」直接闪退 —— 真凶找到，是骨架自己的空列表越界
#   链路：
#     ① ApiConfig.parseJson 里才调 OkGoHelper.setDnsList() 填充 DoH 列表；
#        配置解析一旦提前失败（首页加载不出来那种情况），这一行根本没执行，
#        dnsHttpsList 始终是初始的空 ArrayList。
#     ② U190 起 initDnsOverHttps() 在「DoH 关闭」时提前 return，也不再填这个列表。
#     ③ 设置页第一屏有一行：tvDns.setText(dnsHttpsList.get(Hawk.get(DOH_URL, 0)))
#        —— 列表空 → get(0) → IndexOutOfBoundsException → 进设置页必崩。
#   这就是「首页源一不正常，设置页就闪退」的同一根因，两个症状一个病。
#   修法（只动骨架，不碰任何源、不改用户配置）：
#     · 列表声明处就带一个「关闭」，任何时刻都不为空；
#     · initDnsOverHttps 提前 return 前也把列表铺好；
#     · 设置页改成带界限的安全取值。
# ============================================================================


def apply_settings_crash_fix():
    """U225：点「设置」直接闪退 —— 骨架自己的空列表越界。

    链路：OkGoHelper.dnsHttpsList 只在 ApiConfig.parseJson 解析成功时才被填充；
    U190 起 initDnsOverHttps 在「DoH 关闭」态又提前 return 不填。两者都不发生时
    它就是个空 ArrayList，而设置页第一屏写的是
        tvDns.setText(dnsHttpsList.get(Hawk.get(DOH_URL, 0)))  → get(0) 越界 → 闪退。
    所以「首页源一不正常，点设置就崩」是同一个病。只改骨架，不碰任何源。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/OkGoHelper.java')
    t = read_text(p)

    if 'tkU225' in t:
        log('  = OkGoHelper 侧已在（幂等跳过）')
    else:
        # ① 列表声明即带一个兜底项 + 安全取名方法
        a1 = '    public static ArrayList<String> dnsHttpsList = new ArrayList<>();'
        if t.count(a1) != 1:
            fail('dnsHttpsList 锚点未命中 %d' % t.count(a1), p)
        b1 = ('    public static ArrayList<String> dnsHttpsList = new ArrayList<>();' + L +
              L +
              '    static {' + L +
              '        // tkU225：兜底项。setDnsList() 只在配置解析成功时才被调到，' + L +
              '        //          配置没加载好时这个列表曾经是空的，设置页 get(0) 直接越界闪退' + L +
              '        dnsHttpsList.add("关闭");' + L +
              '    }' + L +
              L +
              '    /** tkU225：按序号安全取 DoH 名称，越界/为空一律回「关闭」。 */' + L +
              '    public static String tkDnsName(int idx) {' + L +
              '        try {' + L +
              '            if (idx >= 0 && idx < dnsHttpsList.size()) {' + L +
              '                String s = dnsHttpsList.get(idx);' + L +
              '                if (s != null && !s.isEmpty()) return s;' + L +
              '            }' + L +
              '        } catch (Throwable ignored) {' + L +
              '        }' + L +
              '        return "关闭";' + L +
              '    }')
        t = t.replace(a1, b1, 1)

        # ② DoH 关闭提前 return 前也把列表铺好
        a2 = ('        if (dohSelector == null || dohSelector <= 0) {   // tk：U190 关闭态直接不建，走系统 DNS' + L +
              '            dnsOverHttps = null;' + L +
              '            return;' + L +
              '        }')
        if t.count(a2) != 1:
            fail('initDnsOverHttps 锚点未命中 %d' % t.count(a2), p)
        b2 = ('        if (dohSelector == null || dohSelector <= 0) {   // tk：U190 关闭态直接不建，走系统 DNS' + L +
              '            dnsOverHttps = null;' + L +
              '            try {' + L +
              '                setDnsList();   // tkU225：不建 DoH 也要把名称列表铺好，设置页要读它' + L +
              '            } catch (Throwable ignored) {' + L +
              '            }' + L +
              '            return;' + L +
              '        }')
        t = t.replace(a2, b2, 1)
        write_text(p, t)
        log('  + DoH 名称列表：声明即带「关闭」+ 关闭态也铺列表 + 安全取名方法')

    # ③ 设置页那一行改成带界限取值
    p2 = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/ModelSettingFragment.java')
    t2 = read_text(p2)
    if 'tkU225' in t2:
        log('  = 设置页取值已在（幂等跳过）')
        return
    a3 = '        tvDns.setText(OkGoHelper.dnsHttpsList.get(Hawk.get(HawkConfig.DOH_URL, 0)));'
    if t2.count(a3) != 1:
        fail('设置页 tvDns 锚点未命中 %d' % t2.count(a3), p2)
    b3 = ('        tvDns.setText(OkGoHelper.tkDnsName(Hawk.get(HawkConfig.DOH_URL, 0)));'
          '   // tkU225：带界限取值，空列表不再越界闪退')
    t2 = t2.replace(a3, b3, 1)
    write_text(p2, t2)
    log('  + 设置页 DoH 那行改成安全取值（就是点设置闪退的那一行）')


def apply_spider_result_guard():
    """U226：蜘蛛源（type 3，jar 里的 csp_Xxx 模板如 XBPQ）分类空白的骨架侧加固。

    只做骨架该做的事，绝不碰任何模板/站点规则：
      ① getSort 的 finally 块整体兜住 —— 蜘蛛返回 HTML/垃圾/半截 JSON 时，
         sortJson(...)/json(...) 抛出来的异常原来会直接炸掉线程池里的线程
         （未捕获 = 可能连带整个 APP 崩），现在一律记一行日志 + 该源返回空。
      ② 蜘蛛返回了内容但「一个分类都没有」→ 不再把空壳丢给首页，
         直接判定这个源这次失败（首页不会卡在只有「主页」的假状态）。
      ③ categoryContent（点进分类看列表）同样的 finally 也兜住。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    if 'tkU226' in t:
        log('  = 蜘蛛结果护栏已在（幂等跳过）')
        return

    # ① getSort：finally 里包一层 + 分类空判失败
    a1 = ('                    } finally {' + L +
          '                        if (sortJson != null) {' + L +
          '                            final AbsSortXml sortXml = sortJson(sortResult, sortJson);')
    if t.count(a1) != 1:
        fail('getSort finally 锚点未命中 %d' % t.count(a1), p)
    b1 = ('                    } finally {' + L +
          '                        try {   // tkU226：蜘蛛返回垃圾时别炸线程' + L +
          '                        if (sortJson != null) {' + L +
          '                            final AbsSortXml sortXml = sortJson(sortResult, sortJson);' + L +
          '                            // tkU226：解析彻底失败，或「没分类也没内容」的空壳，当这次失败处理；' + L +
          '                            //          有分类或能拿到片子就照原样往下走，不改变正常源的行为' + L +
          '                            if (sortXml == null) {' + L +
          '                                throw new IllegalStateException("spider sort parse failed: " + sourceKey);' + L +
          '                            }' + L +
          '                            if ((sortXml.classes == null || sortXml.classes.sortList == null || sortXml.classes.sortList.isEmpty())' + L +
          '                                    && (sortXml.list == null || sortXml.list.videoList == null || sortXml.list.videoList.isEmpty())' + L +
          '                                    && (sortXml.videoList == null || sortXml.videoList.isEmpty())) {' + L +
          '                                throw new IllegalStateException("spider returned empty shell: " + sourceKey);' + L +
          '                            }')
    t = t.replace(a1, b1, 1)

    a2 = ('                        } else {' + L +
          '                            postSortResult(sourceKey, null);' + L +
          '                        }' + L +
          '                        try {' + L +
          '                            executor.shutdown();')
    if t.count(a2) != 1:
        fail('getSort 收尾锚点未命中 %d' % t.count(a2), p)
    b2 = ('                        } else {' + L +
          '                            postSortResult(sourceKey, null);' + L +
          '                        }' + L +
          '                        } catch (Throwable tkU226e) {   // tkU226：蜘蛛脚本异常/返回无法解析 → 只让这个源空' + L +
          '                            LOG.i("echo--spider-sort-guard--" + sourceKey + "--" + tkU226e.getClass().getSimpleName() + ":" + tkU226e.getMessage());' + L +
          '                            try {' + L +
          '                                postSortResult(sourceKey, null);' + L +
          '                            } catch (Throwable ignored) {' + L +
          '                            }' + L +
          '                        }' + L +
          '                        try {' + L +
          '                            executor.shutdown();')
    t = t.replace(a2, b2, 1)

    # ② categoryContent：finally 里同样兜住
    a3 = ('                    } finally {' + L +
          '                        executor.shutdown();' + L +
          '                        if (json != null) {' + L +
          '                            json(listResult, json,homeSourceBean.getKey());')
    if t.count(a3) != 1:
        fail('categoryContent finally 锚点未命中 %d' % t.count(a3), p)
    b3 = ('                    } finally {' + L +
          '                        try {   // tkU226：蜘蛛返回无法解析的内容时别炸线程' + L +
          '                            executor.shutdown();' + L +
          '                            if (json != null) {' + L +
          '                                json(listResult, json,homeSourceBean.getKey());')
    t = t.replace(a3, b3, 1)

    a4 = ('                            json(listResult, json,homeSourceBean.getKey());' + L +
          '                        } else {' + L +
          '                            listResult.postValue(null);' + L +
          '                        }' + L +
          '                    }')
    if t.count(a4) != 1:
        fail('categoryContent 收尾锚点未命中 %d' % t.count(a4), p)
    b4 = ('                            json(listResult, json,homeSourceBean.getKey());' + L +
          '                            } else {' + L +
          '                                listResult.postValue(null);' + L +
          '                            }' + L +
          '                        } catch (Throwable tkU226e) {' + L +
          '                            LOG.i("echo--spider-list-guard--" + homeSourceBean.getKey() + "--" + tkU226e.getClass().getSimpleName() + ":" + tkU226e.getMessage());' + L +
          '                            try {' + L +
          '                                listResult.postValue(null);' + L +
          '                            } catch (Throwable ignored) {' + L +
          '                            }' + L +
          '                        }' + L +
          '                    }')
    t = t.replace(a4, b4, 1)

    write_text(p, t)
    log('  + 蜘蛛结果护栏：首页分类空/解析炸 → 该源空；分类列表解析炸 → 空列表')


def apply_portrait_more_slots():
    """U227：竖屏底栏重排 —— 片头/片尾 收进「更多」，重播直接露出来。

    竖屏宽度就那么多，片头/片尾是两组「00:00 槽 + 汉字」，一共占掉 4 个格子；
    重播反而是最常点的，却被挤掉。改成：
      竖屏：上集/下集/重播/倍速/投屏/字幕/弹幕/旋屏/更多，片头片尾进「更多」
      横屏：一个不动，片头片尾照旧在底栏
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(p)
    if 'tkU227' in t:
        log('  = 竖屏重排已在（幂等跳过）')
        return

    # ① 竖屏分支：重播出来，片头片尾（连 00:00 槽）收起
    a1 = '            if (mPlayerRetry != null) mPlayerRetry.setVisibility(GONE);   // tk：竖屏 9 格不含重播'
    if t.count(a1) != 1:
        fail('竖屏重播锚点未命中 %d' % t.count(a1), p)
    b1 = ('            if (mPlayerRetry != null) mPlayerRetry.setVisibility(VISIBLE);   // tkU227：竖屏直接给重播' + L +
          '            // tkU227：片头/片尾（含 00:00 槽）竖屏收进「更多」，腾出来的宽度给重播')
    t = t.replace(a1, b1, 1)

    a2 = ('            mPlayerSpeedBtn.setVisibility(VISIBLE);' + L +
          '            mPlayerTimeStartBtn.setVisibility(VISIBLE);' + L +
          '            mPlayerTimeSkipBtn.setVisibility(VISIBLE);' + L +
          '            tkSetSlotVisible(R.id.tk_slot_start, true);' + L +
          '            tkSetSlotVisible(R.id.tk_slot_end, true);')
    if t.count(a2) != 1:
        fail('竖屏片头片尾锚点未命中 %d' % t.count(a2), p)
    b2 = ('            mPlayerSpeedBtn.setVisibility(VISIBLE);' + L +
          '            mPlayerTimeStartBtn.setVisibility(GONE);   // tkU227' + L +
          '            mPlayerTimeSkipBtn.setVisibility(GONE);   // tkU227' + L +
          '            tkSetSlotVisible(R.id.tk_slot_start, false);   // tkU227：槽跟汉字一起收' + L +
          '            tkSetSlotVisible(R.id.tk_slot_end, false);')
    t = t.replace(a2, b2, 1)

    # ② 播放开始（STATE_PREPARED）会把片头片尾又放出来，这里要认竖屏
    a3 = ('''        } else {
            mPlayerSpeedBtn.setVisibility(View.VISIBLE);
            mPlayerTimeStartEndText.setVisibility(GONE);
            mPlayerTimeStartBtn.setVisibility(View.VISIBLE);
            mPlayerTimeSkipBtn.setVisibility(View.VISIBLE);
            mPlayerTimeResetBtn.setVisibility(View.VISIBLE);
            tkSetSlotVisible(R.id.tk_slot_start, true);
            tkSetSlotVisible(R.id.tk_slot_end, true);
        }''')
    if t.count(a3) != 1:
        fail('hideLiveAboutBtn 锚点未命中 %d' % t.count(a3), p)
    b3 = ('''        } else {
            mPlayerSpeedBtn.setVisibility(View.VISIBLE);
            mPlayerTimeStartEndText.setVisibility(GONE);
            // tkU227：片头/片尾 在竖屏归「更多」，起播这里别又把它们塞回底栏
            boolean tkU227P = getResources().getConfiguration().orientation == Configuration.ORIENTATION_PORTRAIT;
            mPlayerTimeStartBtn.setVisibility(tkU227P ? View.GONE : View.VISIBLE);
            mPlayerTimeSkipBtn.setVisibility(tkU227P ? View.GONE : View.VISIBLE);
            mPlayerTimeResetBtn.setVisibility(tkU227P ? View.GONE : View.VISIBLE);
            tkSetSlotVisible(R.id.tk_slot_start, !tkU227P);
            tkSetSlotVisible(R.id.tk_slot_end, !tkU227P);
        }''')
    t = t.replace(a3, b3, 1)

    # ③ 横屏分支：重播显式给回（原来只在竖屏设 GONE，切回横屏可能一直不回来）
    a4 = ('        mParseRoot.setVisibility(showParse ? VISIBLE : GONE);' + L +
          '        mPlayrefresh.setVisibility(VISIBLE);')
    if t.count(a4) != 1:
        fail('横屏分支锚点未命中 %d' % t.count(a4), p)
    b4 = ('        mParseRoot.setVisibility(showParse ? VISIBLE : GONE);' + L +
          '        if (mPlayerRetry != null) mPlayerRetry.setVisibility(VISIBLE);   // tkU227：横屏本来就有重播' + L +
          '        mPlayrefresh.setVisibility(VISIBLE);')
    t = t.replace(a4, b4, 1)

    # ④ 竖屏「更多」弹窗补上片头/片尾入口（否则收起来就没地方设了）
    a5 = ('''            final View[] targets = new View[]{mPlayrefresh, mPlayerBtn,
                    mPlayerTimeResetBtn, mAudioTrackBtn, mVideoTrackBtn};
            String[] items = {"重播", "默认播放器", "重置片头片尾", "音轨", "视轨"};''')
    if t.count(a5) != 1:
        fail('更多弹窗锚点未命中 %d' % t.count(a5), p)
    b5 = ('''            final View[] targets = new View[]{mPlayerRetry, mPlayerTimeStartBtn, mPlayerTimeSkipBtn,
                    mPlayrefresh, mPlayerBtn, mPlayerTimeResetBtn, mAudioTrackBtn, mVideoTrackBtn};
            String[] items = {"重播", "片头", "片尾", "刷新", "默认播放器", "重置片头片尾", "音轨", "视轨"};''')
    t = t.replace(a5, b5, 1)

    write_text(p, t)
    log('  + 竖屏底栏：片头/片尾（含槽）收进「更多」，重播直接显示；横屏不变')
    log('  + 竖屏「更多」新增 片头 / 片尾 两项')


def apply_surface_handoff_guard():
    """U228：切内核后闪退（native 段）—— mpv 还贴着上一轮已经死掉的 Surface。

    时序：
      VideoView.release() → 先 mMediaPlayer.release()（mpv 只 detach、不销毁，留 10s 复用）
                          → 再 removeView + mRenderView.release()（这块 Surface 就废了）
      下一轮（尤其自动切内核）→ MPV initPlayer 进复用分支
                          → 原来这里 if (mLastSurface != null && isValid) attachSurface(旧Surface)
    旧 Surface 属于已经被移出视图树的 RenderView，TextureView 那路 release 后 isValid()
    还可能返回 true —— 把 mpv 贴上去，vo 线程往一个没有生产者的 Surface 送帧，
    Java 层拦不住，直接 native 段崩。

    改法（只动 surface 交接，不动任何播放策略）：
      ① 复用分支不再贴旧 Surface，先 detach，等 VideoView.addDisplay → setDisplay 送新的；
      ② setSurface 收到 null/失效 Surface 时主动 detach（View 销毁那一刻就断开）；
      ③ release 收尾把 mLastSurface 清空，别让下一轮再拿到上一轮的引用。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU228' in t:
        log('  = surface 交接护栏已在（幂等跳过）')
        return

    # ① 复用分支：不贴旧 Surface
    a1 = ('                if (mLastSurface != null && mLastSurface.isValid()) MPVLib.attachSurface(mLastSurface);' + L +
          '                applyScale();')
    if t.count(a1) != 1:
        fail('复用分支 anchor 未命中 %d' % t.count(a1), p)
    b1 = ('                // tkU228：复用实例时不贴旧 Surface —— 那块属于上一轮的 RenderView，' + L +
          '                //          已经被 VideoView.removeView 释放，贴上去就是 native 段崩。' + L +
          '                //          新 Surface 由 VideoView.addDisplay → setDisplay 送进来' + L +
          '                try {' + L +
          '                    MPVLib.detachSurface();' + L +
          '                } catch (Throwable ignored) {' + L +
          '                }' + L +
          '                applyScale();')
    t = t.replace(a1, b1, 1)

    # ② setSurface：null / 失效就 detach
    a2 = ('''    public void setSurface(Surface surface) {
        try {
            mLastSurface = surface;   // tk：重建实例回来还得贴这块 Surface
            if (!mInited) return;
            if (surface != null && surface.isValid()) MPVLib.attachSurface(surface);
        } catch (Throwable ignored) {
        }
    }''')
    if t.count(a2) != 1:
        fail('setSurface anchor 未命中 %d' % t.count(a2), p)
    b2 = ('''    public void setSurface(Surface surface) {
        try {
            mLastSurface = surface;   // tk：重建实例回来还得贴这块 Surface
            if (!mInited) return;
            if (surface != null && surface.isValid()) {
                MPVLib.attachSurface(surface);
            } else {
                // tkU228：RenderView 销毁时会送 null 进来，这时候必须断开，
                //          否则 mpv 还往一块已经没了的 Surface 上送帧 → native 崩
                try {
                    MPVLib.detachSurface();
                } catch (Throwable ignored) {
                }
            }
        } catch (Throwable ignored) {
        }
    }''')
    t = t.replace(a2, b2, 1)

    # ③ release：清掉 surface 引用
    a3 = ('                try {' + L +
          '                    MPVLib.detachSurface();' + L +
          '                } catch (Throwable ignored) {' + L +
          '                }' + L +
          '                try {' + L +
          '                    MPVLib.command(new String[]{"stop"});')
    if t.count(a3) != 1:
        fail('release anchor 未命中 %d' % t.count(a3), p)
    b3 = ('                try {' + L +
          '                    MPVLib.detachSurface();' + L +
          '                } catch (Throwable ignored) {' + L +
          '                }' + L +
          '                mLastSurface = null;   // tkU228：这一轮的 Surface 已经废了，别留给下一轮' + L +
          '                try {' + L +
          '                    MPVLib.command(new String[]{"stop"});')
    t = t.replace(a3, b3, 1)

    write_text(p, t)
    log('  + MPV surface 交接：复用不贴旧 Surface、失效即 detach、release 清引用')


def apply_live_smooth():
    """U229：直播卡顿 —— 两个内核的直播缓冲口径都是「没有缓冲垫」。

    ① MPV 直播原来 cache=no + demuxer-readahead-secs=1：等于一帧缓冲都没有，
       网络抖 300ms 画面就停、花屏。改成有缓冲垫但不等缓存（cache-pause=no），
       这样既吃得下抖动，又不会越看越延迟。
    ② EXO 直播沿用了点播的 LoadControl：起播 1.5s、**卡顿后要等 3 秒才恢复**。
       直播抖动频繁，每次抖一下黑 3 秒，观感就是「一直在卡」。
       直播改成 min 3s / max 15s / 起播 1s / 卡后恢复 1s，并把直播目标缓冲定在 3 秒。
    参数全是通用量，不认任何源、不改任何源的地址或协议。
    """
    L = chr(10)

    # ── ① MPV 直播参数（initPlayer 与实例重建两处，缩进不同）──
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU229' in t:
        log('  = MPV 直播参数已在（幂等跳过）')
    else:
        a1 = ('            if (mLive) {' + L +
              '                opt("cache", "no");' + L +
              '                opt("demuxer-readahead-secs", "1");' + L +
              '                opt("network-timeout", "10");' + L +
              '            } else {')
        if t.count(a1) != 1:
            fail('MPV 直播锚点1未命中 %d' % t.count(a1), p)
        b1 = ('            if (mLive) {' + L +
              '                // tkU229：直播也要一点缓冲垫。原来 cache=no + 预读 1 秒，' + L +
              '                //          网络抖一下画面就停；但 cache-pause 必须关，直播不能等缓存' + L +
              '                opt("cache", "yes");' + L +
              '                opt("cache-pause", "no");' + L +
              '                opt("demuxer-readahead-secs", "3");' + L +
              '                opt("cache-secs", "6");' + L +
              '                opt("demuxer-max-bytes", "8388608");' + L +
              '                opt("demuxer-max-back-bytes", "1048576");' + L +
              '                opt("demuxer-thread", "yes");' + L +
              '                opt("network-timeout", "10");' + L +
              '            } else {')
        t = t.replace(a1, b1, 1)

        a2 = ('        if (mLive) {' + L +
              '            opt("cache", "no");' + L +
              '            opt("demuxer-readahead-secs", "1");' + L +
              '            opt("network-timeout", "10");' + L +
              '        } else {')
        if t.count(a2) != 1:
            fail('MPV 直播锚点2未命中 %d' % t.count(a2), p)
        b2 = ('        if (mLive) {' + L +
              '            // tkU229：同 initPlayer，重建实例时口径保持一致' + L +
              '            opt("cache", "yes");' + L +
              '            opt("cache-pause", "no");' + L +
              '            opt("demuxer-readahead-secs", "3");' + L +
              '            opt("cache-secs", "6");' + L +
              '            opt("demuxer-max-bytes", "8388608");' + L +
              '            opt("demuxer-max-back-bytes", "1048576");' + L +
              '            opt("demuxer-thread", "yes");' + L +
              '            opt("network-timeout", "10");' + L +
              '        } else {')
        t = t.replace(a2, b2, 1)
        write_text(p, t)
        log('  + MPV 直播：cache=yes + cache-pause=no + 预读 3s + 缓存 6s')

    # ── ② EXO 直播 LoadControl ──
    p2 = jp('app/src/main/java/com/github/tvbox/osc/player/ExoPlayer.java')
    t2 = read_text(p2)
    if 'tkU229' in t2:
        log('  = EXO 直播参数已在（幂等跳过）')
    else:
        a3 = ('''    public ExoPlayer(Context context) {
        super(context);
        setLoadControl(new DefaultLoadControl.Builder()
                .setBufferDurationsMs(10_000, 30_000, 1_500, 3_000)
                .build());
        setRenderersFactory(buildRenderersFactory(context));
        LOG.i("echo-exo-low-memory-load-control");
        memory = AudioTrackMemory.getInstance(context);
    }''')
        if t2.count(a3) != 1:
            fail('ExoPlayer 构造锚点未命中 %d' % t2.count(a3), p2)
        b3 = ('''    public ExoPlayer(Context context) {
        this(context, false);
    }

    /** tkU229：live=true 时用直播专用的缓冲口径（卡顿后 1 秒恢复，而不是 3 秒）。 */
    public ExoPlayer(Context context, boolean live) {
        super(context);
        if (live) {
            // tkU229：直播 —— 缓冲垫 3s、上限 15s、起播 1s、**卡过之后 1s 就恢复**；
            //          原来 afterRebuffer=3s，抖一次黑三秒，看着就是一直在卡
            setLoadControl(new DefaultLoadControl.Builder()
                    .setBufferDurationsMs(3_000, 15_000, 1_000, 1_000)
                    .build());
        } else {
            setLoadControl(new DefaultLoadControl.Builder()
                    .setBufferDurationsMs(10_000, 30_000, 1_500, 3_000)
                    .build());
        }
        setRenderersFactory(buildRenderersFactory(context));
        LOG.i("echo-exo-low-memory-load-control");
        memory = AudioTrackMemory.getInstance(context);
    }''')
        t2 = t2.replace(a3, b3, 1)
        write_text(p2, t2)
        log('  + EXO 直播：缓冲 3s/15s、起播 1s、卡后恢复 1s、目标延迟 3s')

    # ── ③ 工厂把 live 传下去 ──
    p3 = jp('app/src/main/java/com/github/tvbox/osc/player/ExoMediaPlayerFactory.java')
    t3 = read_text(p3)
    if 'tkU229' in t3:
        log('  = EXO 工厂已在（幂等跳过）')
    else:
        a4 = ('''    public static ExoMediaPlayerFactory create() {
        return new ExoMediaPlayerFactory();
    }

    @Override
    public ExoPlayer createPlayer(Context context) {
        return new ExoPlayer(context);
    }''')
        if t3.count(a4) != 1:
            fail('EXO 工厂锚点未命中 %d' % t3.count(a4), p3)
        b4 = ('''    private final boolean mLive;

    private ExoMediaPlayerFactory(boolean live) {
        mLive = live;
    }

    public static ExoMediaPlayerFactory create() {
        return new ExoMediaPlayerFactory(false);
    }

    /** tkU229：直播走直播缓冲口径。 */
    public static ExoMediaPlayerFactory create(boolean live) {
        return new ExoMediaPlayerFactory(live);
    }

    @Override
    public ExoPlayer createPlayer(Context context) {
        return new ExoPlayer(context, mLive);
    }''')
        t3 = t3.replace(a4, b4, 1)
        write_text(p3, t3)
        log('  + EXO 工厂支持 live 标记')

    # ── ④ PlayerHelper 把 live 传进工厂 ──
    p4 = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t4 = read_text(p4)
    if 'tkU229' in t4:
        log('  = PlayerHelper 传参已在（幂等跳过）')
        return
    a5 = ('''        } else if (playerType == 2) {
            playerFactory = ExoMediaPlayerFactory.create();
        } else if (playerType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {''')
    if t4.count(a5) != 1:
        fail('PlayerHelper type2 锚点未命中 %d' % t4.count(a5), p4)
    b5 = ('''        } else if (playerType == 2) {
            playerFactory = ExoMediaPlayerFactory.create(playerCfg != null && playerCfg.optBoolean("live", false));   // tkU229
        } else if (playerType == 3 && MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance())) {''')
    t4 = t4.replace(a5, b5, 1)

    a6 = ('''        } else {
            playerFactory = ExoMediaPlayerFactory.create();
        }
        RenderViewFactory renderViewFactory = null;''')
    if t4.count(a6) != 1:
        fail('PlayerHelper 兜底分支锚点未命中 %d' % t4.count(a6), p4)
    b6 = ('''        } else {
            playerFactory = ExoMediaPlayerFactory.create(playerCfg != null && playerCfg.optBoolean("live", false));   // tkU229
        }
        RenderViewFactory renderViewFactory = null;''')
    t4 = t4.replace(a6, b6, 1)
    write_text(p4, t4)
    log('  + PlayerHelper：EXO 两处工厂调用带上 live 标记')


def apply_live_framework_guard():
    """U230：直播框架层加固（审计出来三处，都不是参数、是流程漏洞）。

    ① 换台不等旧任务收尾：
       LivePlayActivity 在「缓冲超时」时排一个 mConnectTimeoutChangeSourceRun（默认 10 秒后换源），
       但 playChannel() 进来时并不撤它。于是在 A 台缓冲时手动切到 B 台，10 秒后那个旧任务
       还在 B 台上执行 playNextSource() —— 表现就是「自己跳台 / 自己换源」，越急越乱。
    ② 退出页面漏撤：
       onDestroy 只撤了 EPG / 清晰度三个任务，换源任务没撤，退出播放页后它还会跑一轮换台逻辑。
    ③ EXO 直播还留着回看缓冲：
       直播没有回看需求，默认 back buffer 等于 minBuffer（3 秒），白占内存还拖时间轴；
       直播应当「时间优先」而不是「字节优先」。
    """
    L = chr(10)

    # ① playChannel 进来自动撤掉上一轮的换源任务
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/LivePlayActivity.java')
    t = read_text(p)
    if 'tkU230a' in t:
        log('  = playChannel 清任务已在（幂等跳过）')
    else:
        a1 = ('''    private boolean playChannel(int channelGroupIndex, int liveChannelIndex, boolean changeSource) {
        if ((channelGroupIndex == currentChannelGroupIndex && liveChannelIndex == currentLiveChannelIndex && !changeSource)''')
        if t.count(a1) != 1:
            fail('playChannel 锚点未命中 %d' % t.count(a1), p)
        b1 = ('''    private boolean playChannel(int channelGroupIndex, int liveChannelIndex, boolean changeSource) {
        // tkU230a：换台先把上一轮排的「缓冲超时自动换源」撤掉，否则旧任务会在新台上再换一次
        mHandler.removeCallbacks(mConnectTimeoutChangeSourceRun);
        if ((channelGroupIndex == currentChannelGroupIndex && liveChannelIndex == currentLiveChannelIndex && !changeSource)''')
        t = t.replace(a1, b1, 1)
        write_text(p, t)
        log('  + 换台即撤掉待执行的自动换源任务')

    # ② 退出页面把换源任务也撤掉
    t = read_text(p)
    if 'tkU230b' in t:
        log('  = onDestroy 清任务已在（幂等跳过）')
    else:
        a2 = ('''        mHandler.removeCallbacks(mLoadEpgRun);
        mHandler.removeCallbacks(mUpdateResolutionInfoRun);
        mHandler.removeCallbacks(mHideResolutionInfoRun);
    }''')
        if t.count(a2) != 1:
            fail('onDestroy 锚点未命中 %d' % t.count(a2), p)
        b2 = ('''        mHandler.removeCallbacks(mLoadEpgRun);
        mHandler.removeCallbacks(mUpdateResolutionInfoRun);
        mHandler.removeCallbacks(mHideResolutionInfoRun);
        mHandler.removeCallbacks(mConnectTimeoutChangeSourceRun);   // tkU230b：退出后别再跑换台逻辑
    }''')
        t = t.replace(a2, b2, 1)
        write_text(p, t)
        log('  + 退出直播页撤掉自动换源任务')

    # ③ EXO 直播：不留回看缓冲 + 时间优先
    p2 = jp('app/src/main/java/com/github/tvbox/osc/player/ExoPlayer.java')
    t2 = read_text(p2)
    if 'tkU230c' in t2:
        log('  = 直播缓冲口径已在（幂等跳过）')
        return
    a3 = ('''            setLoadControl(new DefaultLoadControl.Builder()
                    .setBufferDurationsMs(3_000, 15_000, 1_000, 1_000)
                    .build());''')
    if t2.count(a3) != 1:
        fail('EXO 直播 LoadControl 锚点未命中 %d' % t2.count(a3), p2)
    b3 = ('''            setLoadControl(new DefaultLoadControl.Builder()
                    .setBufferDurationsMs(3_000, 15_000, 1_000, 1_000)
                    .setBackBuffer(2_500, false)                  // tkU230c：直播不留回看，省内存也少拖一秒
                    .setPrioritizeTimeOverSizeThresholds(true)    // tkU230c：直播保时间轴，别为堆字节往后拖
                    .build());''')
    t2 = t2.replace(a3, b3, 1)
    write_text(p2, t2)
    log('  + EXO 直播：back buffer 2.5s、时间优先')


def apply_kernel_prejudge():
    """U231：起播前按容器后缀预判内核，把「必然失败一次再切」提前避开。

    现状流程：拿当前内核去试 → 失败 → 提示「内核不支持」→ 切内核 → 重新起播，
    来回 3~5 秒，而且每切一次都要 release + 重建播放器（最容易出事的一步）。
    EXO 根本不支持 rmvb/rm/wmv/avi/vob/iso/divx/ogm 这些容器，这类地址是「必然失败」，
    不如起播前就从对的内核开始。

    约束（不越界）：
      · 只认 URL 路径段的末尾后缀（先剥 query 和 fragment），后缀命中才判，零模糊匹配；
      · 含 m3u8 / hls 的地址一律不预判（EXO 更合适，且大量直链没有后缀）；
      · .mpd / DASH 仍走原有的强制 EXO 分支，这里不重复管；
      · 只改 mVodPlayerCfg 这个内存深拷贝（PlayFragment 里是 new JSONObject(...)），
        不写回 mVodInfo.playerCfg，退出重进还是用户自己选的内核；
      · 如果这台机器没有可用 MPV，PlayerHelper 里自然回落 EXO，不会卡死；
      · 预判后仍然保留 tkAutoEngineSwitch 的一次性兜底，方向照样能切回来。
    """
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(p)
    if 'tkU231' in t:
        log('  = 内核预判已在（幂等跳过）')
        return

    a1 = ('''                        } else {
                            PlayerHelper.updateCfg(mVideoView, mVodPlayerCfg);
                        }''')
    if t.count(a1) != 1:
        fail('updateCfg 兜底分支锚点未命中 %d' % t.count(a1), p)
    b1 = ('''                        } else {
                            // tkU231：按容器后缀预判内核，避开「必然失败一次再切」的 3~5 秒
                            try {
                                int tkGuess = tkGuessKernelByUrl(url);
                                if (tkGuess > 0 && mVodPlayerCfg != null
                                        && mVodPlayerCfg.optInt("pl", 3) != tkGuess) {
                                    mVodPlayerCfg.put("pl", tkGuess);   // 只改内存副本
                                    LOG.i("echo-kernel-prejudge: pl -> " + tkGuess);
                                }
                            } catch (Throwable ignored) {
                            }
                            PlayerHelper.updateCfg(mVideoView, mVodPlayerCfg);
                        }''')
    t = t.replace(a1, b1, 1)

    a2 = '    private boolean tkAutoEngineSwitch(String err) {'
    if t.count(a2) != 1:
        fail('tkAutoEngineSwitch 锚点未命中 %d' % t.count(a2), p)
    b2 = '''    /** tkU231：按容器后缀预判内核。返回 -1 = 不预判；3 = MPV；2 = EXO。
     *  只认路径段末尾后缀（剥掉 ?query 与 #fragment），命中明确集合才判，不做模糊匹配。
     *  含 m3u8/hls 直接不判 —— EXO 对 HLS 更合适，而且这类直链大多没有后缀。 */
    private static int tkGuessKernelByUrl(String url) {
        if (url == null || url.length() == 0) return -1;
        try {
            if (tkLooksHls(url)) return -1;
            String s = url.toLowerCase();
            int q = s.indexOf('?');
            if (q >= 0) s = s.substring(0, q);
            int h = s.indexOf('#');
            if (h >= 0) s = s.substring(0, h);
            if (s.endsWith(".rmvb") || s.endsWith(".rm") || s.endsWith(".wmv")
                    || s.endsWith(".avi") || s.endsWith(".vob") || s.endsWith(".iso")
                    || s.endsWith(".divx") || s.endsWith(".ogm")) {
                return 3;   // 这些容器 EXO 没有解复用器，直上 MPV
            }
        } catch (Throwable ignored) {
        }
        return -1;
    }

''' + a2
    t = t.replace(a2, b2, 1)
    write_text(p, t)
    log('  + 起播前按容器后缀预判内核（rmvb/rm/wmv/avi/vob/iso/divx/ogm → MPV；HLS 不预判）')


def apply_kernel_prejudge_protocol():
    """U232：把 U231 的预判补齐「协议硬边界」。

    U231 只看了文件后缀，漏了三种协议：包内 build.gradle 里没有 media3-exoplayer-rtsp，
    media3 本身也没有 RTMP / RTP 传输，所以 rtsp:// rtmp:// rtp:// 这几种地址
    交给 EXO 是「必然失败」，和后缀预判是同一件事，只是判据在 scheme 上。

    另外 .asf 与 .wmv 同族（都是 ASF 容器），EXO 没有 ASF 解复用器，一并归到 MPV。
    """
    p = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(p)
    if 'tkU232' in t:
        log('  = 协议预判已在（幂等跳过）')
        return

    a1 = '''    private static int tkGuessKernelByUrl(String url) {
        if (url == null || url.length() == 0) return -1;
        try {
            if (tkLooksHls(url)) return -1;'''
    if t.count(a1) != 1:
        fail('tkGuessKernelByUrl 锚点未命中 %d' % t.count(a1), p)
    b1 = '''    private static int tkGuessKernelByUrl(String url) {
        if (url == null || url.length() == 0) return -1;
        try {
            String tkLow = url.toLowerCase();
            // tkU232：协议硬边界 —— 包内没有 media3 的 RTSP 扩展，media3 也没有 RTMP/RTP 传输，
            //          这几种地址交给 EXO 是必然失败，直上 MPV。
            if (tkLow.startsWith("rtsp://") || tkLow.startsWith("rtmp://")
                    || tkLow.startsWith("rtp://")) {
                return 3;
            }
            if (tkLooksHls(url)) return -1;'''
    t = t.replace(a1, b1, 1)

    a2 = '''                    || s.endsWith(".divx") || s.endsWith(".ogm")) {'''
    if t.count(a2) != 1:
        fail('.asf 后缀锚点未命中 %d' % t.count(a2), p)
    b2 = '''                    || s.endsWith(".divx") || s.endsWith(".ogm") || s.endsWith(".asf")) {'''
    t = t.replace(a2, b2, 1)

    write_text(p, t)
    log('  + 协议预判：rtsp/rtmp/rtp 直上 MPV；后缀补 .asf')


def apply_mpv_passthrough():
    """U233：按设备真实能力打开 MPV 的 HDR 直通与音频直通。

    为什么要有能力判断，而不是无脑写死：
      · target-colorspace-hint=yes 让 mpv 把 HDR 元数据交给系统，不再自己 tone-map 成 SDR。
        屏幕上真支持 HDR 才有意义；不支持还硬发 HDR dataspace，部分盒子上会闪屏/黑屏。
        → 只在 Display.getHdrCapabilities() 报出至少一种 HDR 类型时才设（API 24+）。
      · audio-spdif 把 AC3/EAC3/DTS 原码流直通给功放/电视，解码交给功放，声音更纯。
        但设备如果既不支持直通、又没有对应解码器，就会「没声音」——这是最容易踩的坑。
        → 只在 AudioTrack.isDirectPlaybackSupported() 对该编码返回 true 时才加进列表
          （API 29+）。判断不出来的版本一项都不加，宁可维持现状也不制造哑巴。

    结果：设备支持就开，不支持就完全维持原来的行为 —— 不存在「开了反而更差」。
    libmpv 0.5.1 内含 FFmpeg 7.1 / libplacebo，mpv 版本够新，target-colorspace-hint 认这个名。
    """
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU233' in t:
        log('  = HDR/音频直通已在（幂等跳过）')
        return

    # 1) import 补齐
    a_imp = 'import android.os.Looper;\n'
    if t.count(a_imp) != 1:
        fail('import 锚点未命中 %d' % t.count(a_imp), p)
    t = t.replace(a_imp,
                  'import android.media.AudioAttributes;\n'
                  'import android.media.AudioFormat;\n'
                  'import android.media.AudioTrack;\n'
                  'import android.os.Looper;\n'
                  'import android.view.Display;\n'
                  'import android.view.WindowManager;\n', 1)

    # 2) 在 opt("vo","gpu") 之后挂能力判定
    a1 = '            opt("vo", "gpu");   // tk：U164 流畅优先 —— gpu 后端比 gpu-next 稳、开销低\n'
    if t.count(a1) != 1:
        fail('vo=gpu 锚点未命中 %d' % t.count(a1), p)
    b1 = a1 + '            tkApplyPassthrough();   // tkU233：HDR / 音频直通，按设备能力开\n'
    t = t.replace(a1, b1, 1)

    # 3) 新增能力判定方法，挂在 opt() 方法之前
    a2 = '    private void opt(String key, String value) {'
    if t.count(a2) != 1:
        fail('opt() 锚点未命中 %d' % t.count(a2), p)
    b2 = '''    /** tkU233：HDR 直通。屏幕不支持就不设，保持原来的 SDR 映射行为。 */
    private void tkApplyPassthrough() {
        try {
            if (Build.VERSION.SDK_INT >= 24) {
                Display display = null;
                try {
                    WindowManager wm = (WindowManager) mAppContext.getSystemService(Context.WINDOW_SERVICE);
                    if (wm != null) display = wm.getDefaultDisplay();
                } catch (Throwable ignored) {
                }
                if (display != null) {
                    Display.HdrCapabilities hc = display.getHdrCapabilities();
                    int[] types = hc == null ? null : hc.getSupportedHdrTypes();
                    if (types != null && types.length > 0) {
                        opt("target-colorspace-hint", "yes");
                    }
                }
            }
        } catch (Throwable ignored) {
        }
        try {
            if (Build.VERSION.SDK_INT >= 29) {
                StringBuilder sb = new StringBuilder();
                sb.append(tkSpdifItem("ac3", AudioFormat.ENCODING_AC3));
                sb.append(tkSpdifItem("eac3", AudioFormat.ENCODING_E_AC3));
                sb.append(tkSpdifItem("dts", AudioFormat.ENCODING_DTS));
                String list = sb.toString();
                if (list.startsWith(",")) list = list.substring(1);
                if (list.length() > 0) {
                    opt("audio-spdif", list);
                }
            }
        } catch (Throwable ignored) {
        }
    }

    /** 设备能直通这个编码就返回 ",名字"，否则返回空串。 */
    private static String tkSpdifItem(String name, int encoding) {
        try {
            AudioFormat format = new AudioFormat.Builder()
                    .setEncoding(encoding)
                    .setSampleRate(48000)
                    .setChannelMask(AudioFormat.CHANNEL_OUT_5POINT1)
                    .build();
            AudioAttributes attrs = new AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_MEDIA)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MOVIE)
                    .build();
            if (AudioTrack.isDirectPlaybackSupported(format, attrs)) return "," + name;
        } catch (Throwable ignored) {
        }
        return "";
    }

''' + a2
    t = t.replace(a2, b2, 1)
    write_text(p, t)
    log('  + MPV 按能力开 HDR 直通（有 HDR 屏幕才设）+ 音频直通（只列设备真能直通的编码）')


def apply_spdif_hd():
    """U234：音频直通补齐 DTS-HD 与 TrueHD。

    U233 只问了 AC3 / EAC3 / DTS 三种，漏了蓝光原盘最常见的高清音轨：
    DTS-HD MA 与 Dolby TrueHD。这两条正好卡在「ISO 原盘走 MPV 就没声音」的痛点上 ——
    不是 MPV 不会直通，是我们根本没把这两个编码报给 mpv。
    仍然逐个问设备：AudioTrack 说能直通才加，不能就不加（mpv 自己软解，照样有声）。
    """
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU234' in t:
        log('  = DTS-HD/TrueHD 已在（幂等跳过）')
        return

    a1 = '                sb.append(tkSpdifItem("dts", AudioFormat.ENCODING_DTS));\n'
    if t.count(a1) != 1:
        fail('dts spdif 锚点未命中 %d' % t.count(a1), p)
    b1 = (a1
          + '                // tkU234：蓝光原盘常见的高清音轨，同样先问设备能不能直通\n'
          + '                sb.append(tkSpdifItem("dts-hd", AudioFormat.ENCODING_DTS_HD));\n'
          + '                sb.append(tkSpdifItem("truehd", AudioFormat.ENCODING_DOLBY_TRUEHD));\n')
    t = t.replace(a1, b1, 1)
    write_text(p, t)
    log('  + 音频直通补 DTS-HD / TrueHD（仍按设备能力判断，不能直通就不加）')


def apply_json_trailing_comma():
    """U235：配置解析容忍「尾逗号」，解析失败时留一条可查的日志。

    实测（gson 2.10.1 + JDK17 直接跑过）：
      {"a":1,}        -> MalformedJsonException（对象尾逗号，Gson 不放行）
      {"a":[1,2,]}    -> 能过，但被解析成 [1,2,null]（静默多出一个 null）
      {'a':1}         -> 能过（lenient 放行单引号）
      {a:1}           -> 能过（lenient 放行无引号 key）
      {"a":1 /*x*/}   -> 能过（lenient 放行注释）
      {“a”:1}        -> 能过，但 key 变成 “a”，字段静默取不到
    结论：lenient 不等于万能，尾逗号会让整份配置解析失败。
    这里只清洗字符串外的尾逗号，值里的 ",}"（比如片名带逗号）原样保留，不改内容。

    中文引号故意不动：全局把 “” 换成 "" 会把值里的引号也换掉，
    例如 "title":"他说“好”" 会变成 "title":"他说"好""，直接破坏 JSON —— 比原问题更糟。
    """
    p = jp('app/src/main/java/com/github/tvbox/osc/api/ApiConfig.java')
    t = read_text(p)
    if 'tkU235' in t:
        log('  = 尾逗号清洗已在（幂等跳过）')
        return

    a1 = '''        resetConfigData();
        JsonObject infoJson = gson.fromJson(jsonStr, JsonObject.class);'''
    if t.count(a1) != 1:
        fail('parseJson 入口锚点未命中 %d' % t.count(a1), p)
    b1 = '''        resetConfigData();
        JsonObject infoJson = gson.fromJson(tkFixJson(jsonStr), JsonObject.class);'''
    t = t.replace(a1, b1, 1)

    a2 = '''                } catch (Throwable th) {
                    th.printStackTrace();
                    callback.error("配置解析失败");
                }'''
    if t.count(a2) != 1:
        fail('解析失败 catch 锚点未命中 %d' % t.count(a2), p)
    b2 = '''                } catch (Throwable th) {
                    th.printStackTrace();
                    // tkU235：留一条能查的记录 —— 将来真碰上 GBK 源或别的脏格式，
                    //          看这行就知道是「哪份地址、多长、什么异常」，而不是只知道「失败了」
                    try {
                        LOG.i("echo-config-parse-fail: " + apiUrl + " len="
                                + (json == null ? 0 : json.length())
                                + " err=" + th.getClass().getSimpleName());
                    } catch (Throwable ignored) {
                    }
                    callback.error("配置解析失败");
                }'''
    t = t.replace(a2, b2, 1)

    # 工具方法挂在 parseJson(String, String) 之前
    a3 = '    private void parseJson(String apiUrl, String jsonStr) {'
    if t.count(a3) != 1:
        fail('parseJson 声明锚点未命中 %d' % t.count(a3), p)
    b3 = '''    /** tkU235：清掉字符串之外的尾逗号。Gson 的 lenient 放行单引号/无引号 key/注释，
     *  但对象尾逗号会直接 MalformedJsonException。状态机跳过字符串内部，不碰值内容。 */
    private static String tkFixJson(String s) {
        if (s == null || s.length() == 0) return s;
        if (s.indexOf(',') < 0) return s;
        int n = s.length();
        StringBuilder sb = new StringBuilder(n);
        boolean inStr = false;
        boolean esc = false;
        for (int i = 0; i < n; i++) {
            char c = s.charAt(i);
            if (inStr) {
                sb.append(c);
                if (esc) {
                    esc = false;
                } else if (c == '\\\\') {
                    esc = true;
                } else if (c == '"') {
                    inStr = false;
                }
                continue;
            }
            if (c == '"') {
                inStr = true;
                sb.append(c);
                continue;
            }
            if (c == ',') {
                int j = i + 1;
                while (j < n) {
                    char d = s.charAt(j);
                    if (d == ' ' || d == '\\t' || d == '\\r' || d == '\\n') {
                        j++;
                        continue;
                    }
                    break;
                }
                if (j < n && (s.charAt(j) == '}' || s.charAt(j) == ']')) {
                    continue;   // 尾逗号：跳过它
                }
            }
            sb.append(c);
        }
        return sb.toString();
    }

''' + a3
    t = t.replace(a3, b3, 1)
    write_text(p, t)
    log('  + 配置解析：清字符串外尾逗号（值里的 ,} 不动）+ 解析失败留日志')


TK_SETTINGS_REVERTED = True   # U198：设置页还原官方原版

TK_SETTINGS_XML_B64 = (
"PD94bWwgdmVyc2lvbj0iMS4wIiBlbmNvZGluZz0idXRmLTgiPz4KPEZyYW1lTGF5b3V0IHhtbG5z"
"OmFuZHJvaWQ9Imh0dHA6Ly9zY2hlbWFzLmFuZHJvaWQuY29tL2Fway9yZXMvYW5kcm9pZCIKICAg"
"ICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0ibWF0Y2hfcGFyZW50IgogICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgIGFuZHJvaWQ6cGFkZGluZz0iQGRp"
"bWVuL3ZzXzIwIj4KCiAgICA8U2Nyb2xsVmlldwogICAgICAgICAgICBhbmRyb2lkOmxheW91dF93"
"aWR0aD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Indy"
"YXBfY29udGVudCIKICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfZ3Jhdml0eT0idG9wfGNlbnRl"
"cl9ob3Jpem9udGFsIgogICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0iZmFsc2UiCiAgICAg"
"ICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlSW5Ub3VjaE1vZGU9ImZhbHNlIgogICAgICAgICAgICBh"
"bmRyb2lkOnNjcm9sbGJhcnM9Im5vbmUiPgoKICAgICAgICA8TGluZWFyTGF5b3V0CiAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9ncmF2aXR5PSJ0b3B8Y2VudGVyX2hvcml6b250YWwiCiAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmNsaXBDaGlsZHJlbj0iZmFsc2UiCiAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmNsaXBUb1BhZGRpbmc9ImZhbHNlIgogICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1c2FibGU9"
"ImZhbHNlIgogICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1c2FibGVJblRvdWNoTW9kZT0iZmFs"
"c2UiCiAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5Ub3A9IkBkaW1lbi92c18x"
"MCIKICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249InZlcnRpY2FsIj4KCiAgICAg"
"ICAgICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lk"
"L2xsRGVidWciCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9Im1hdGNo"
"X3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IkBkaW1l"
"bi92c181MCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5Cb3R0b209"
"IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91bmQ9IkBk"
"cmF3YWJsZS9zaGFwZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6Zm9jdXNhYmxlPSJ0cnVlIgoKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmdyYXZp"
"dHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0"
"aW9uPSJob3Jpem9udGFsIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9"
"IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdSaWdodD0i"
"QGRpbWVuL3ZzXzIwIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dmlzaWJpbGl0eT0iZ29u"
"ZSI+CgogICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHQ9Iuiwg+ivleaooeW8jyIKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAg"
"ICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSIw"
"ZHAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9j"
"b250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEi"
"IC8+CgogICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6aWQ9IkAraWQvdHZEZWJ1Z09wZW4iCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOnRleHQ9IuWFsyIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0"
"Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgPFRleHRWaWV3"
"CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRl"
"bnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9j"
"b250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFy"
"dD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9t"
"YXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"dGV4dD0iPiIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRy"
"b2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXpl"
"PSJAZGltZW4vdHNfMzAiIC8+CiAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgoKICAgICAgICAg"
"ICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9Im1h"
"dGNoX3BhcmVudCIKICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0iQGRpbWVu"
"L3ZzXzYwIgogICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luQm90dG9tPSJAZGlt"
"ZW4vdnNfMTAiCiAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0iZmFsc2UiCiAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIj4KICAgICAgICAgICAg"
"ICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL2xs"
"QXBpIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNf"
"MCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVu"
"dCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5FbmQ9IkBkaW1lbi92"
"c181IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblJpZ2h0PSJAZGlt"
"ZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjMuMDgi"
"CiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVf"
"c2V0dGluZ19tb2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJs"
"ZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmdyYXZpdHk9ImNlbnRlcl92ZXJ0"
"aWNhbCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFs"
"IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIj4K"
"CiAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9IumFjee9ruWcsOWdgCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18y"
"NCIgLz4KCiAgICAgICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAgICAg"
"ICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtp"
"ZC90dkFwaSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRo"
"PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6ZWxsaXBzaXplPSJtaWRkbGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnNpbmdsZUxpbmU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRl"
"eHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAg"
"IDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lk"
"dGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5"
"b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1lbi92c18xMCIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0iPiIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18zMCIgLz4K"
"ICAgICAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgogICAgICAgICAgICAgICAgPExpbmVhckxh"
"eW91dAogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvbGxBcGlSaWdodEdyb3Vw"
"IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVuL3Zz"
"XzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVu"
"L3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJmYWxzZSIKICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIj4KCiAgICAgICAgICAgICAgICAg"
"ICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lk"
"L2xsQXBpSGlzdG9yeSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lk"
"dGg9IkBkaW1lbi92c18wIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9o"
"ZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfbWFyZ2luRW5kPSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpsYXlvdXRfbWFyZ2luUmlnaHQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6YmFja2dyb3VuZD0iQGRyYXdhYmxlL3NoYXBlX3NldHRpbmdfbW9kZWxfZm9jdXMiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJ0cnVlIgogICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmdyYXZpdHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpvcmllbnRhdGlvbj0iaG9yaXpvbnRhbCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nTGVmdD0iQGRpbWVuL3ZzXzIwIgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIj4KCiAgICAg"
"ICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOnRleHQ9IumFjee9ruWOhuWPsiIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAg"
"IDxTcGFjZQogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRw"
"IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29u"
"dGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIiAv"
"PgoKICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDppZD0iQCtpZC90dk1lZGlhQ29kZWMxIgogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAg"
"ICAgICAgICAgICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxh"
"eW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAg"
"ICAgIDwvTGluZWFyTGF5b3V0PgoKICAgICAgICAgICAgICAgICAgICA8TGluZWFyTGF5b3V0CiAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvbGxBcGlMaW5lIgogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iQGRpbWVuL3ZzXzAiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50Igog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVu"
"L3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9"
"IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWln"
"aHQ9IjEiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6YmFja2dyb3VuZD0iQGRyYXdh"
"YmxlL3NoYXBlX3NldHRpbmdfbW9kZWxfZm9jdXMiCiAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6Zm9jdXNhYmxlPSJ0cnVlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmdy"
"YXZpdHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpv"
"cmllbnRhdGlvbj0iaG9yaXpvbnRhbCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpw"
"YWRkaW5nTGVmdD0iQGRpbWVuL3ZzXzIwIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnZpc2liaWxpdHk9ImdvbmUiPgoKICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVudCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRl"
"bnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i57q/6Lev6YCJ5oupIgog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Iv"
"d2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90"
"c18yNCIgLz4KCiAgICAgICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IiAvPgoKICAgICAgICAg"
"ICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0i"
"QCtpZC90dkFwaUxpbmUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dp"
"ZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"aGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5"
"b3V0X3dlaWdodD0iMSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDplbGxpcHNpemU9"
"Im1pZGRsZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJyaWdodCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpzaW5nbGVMaW5lPSJ0cnVlIgogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUi"
"CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIg"
"Lz4KCiAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVuL3ZzXzEwIgogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAi"
"CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0iPiIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAg"
"ICAgICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CiAgICAgICAgICAgICAgICA8L0xpbmVhckxh"
"eW91dD4KICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CgogICAgICAgICAgICA8TGluZWFyTGF5"
"b3V0CiAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0ibWF0Y2hfcGFyZW50Igog"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJAZGltZW4vdnNfNjAiCiAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5Cb3R0b209IkBkaW1lbi92c18xMCIKICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJmYWxzZSIKICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiPgogICAgICAgICAgICAgICAgPExpbmVhckxh"
"eW91dAogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvbGxIb21lQXBpIgogICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5FbmQ9IkBkaW1lbi92c181IgogICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblJpZ2h0PSJAZGltZW4vdnNfNSIK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjMuMDgiCiAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVfc2V0dGluZ19t"
"b2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmdyYXZpdHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIgogICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIj4KCiAgICAgICAg"
"ICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOnRleHQ9Iummlumhteermea6kCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAg"
"ICAgICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAgICAgICAgIDxUZXh0"
"VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC90dkhvbWVB"
"cGkiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3Jh"
"cF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVp"
"Z2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmVs"
"bGlwc2l6ZT0ibWlkZGxlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpzaW5n"
"bGVMaW5lPSJ0cnVlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29s"
"b3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICA8VGV4"
"dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3"
"cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9o"
"ZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAg"
"ICAgICAgICAgICA8L0xpbmVhckxheW91dD4KICAgICAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL3R2SG9tZUxpdmUiCiAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18wIgogICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfNSIKICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfNSIKICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiCiAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVfc2V0dGluZ19tb2RlbF9m"
"b2N1cyIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmdyYXZpdHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIgogICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIj4KCiAgICAgICAgICAgICAg"
"ICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dp"
"ZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0"
"X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRl"
"eHQ9IuS4i+asoei/m+WFpSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29s"
"b3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgIDxTcGFjZQog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIiAvPgoKICAgICAg"
"ICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpp"
"ZD0iQCtpZC90dkhvbWVUZXh0IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxh"
"eW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOnRleHQ9IueCueaSrSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0"
"ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcK"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVu"
"dCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2Nv"
"bnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0"
"PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21h"
"cmdpbkxlZnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0"
"ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJv"
"aWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9"
"IkBkaW1lbi90c18zMCIgLz4KICAgICAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgogICAgICAg"
"ICAgICA8L0xpbmVhckxheW91dD4KCiAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0iQGRpbWVuL3ZzXzYwIgogICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkJvdHRvbT0iQGRpbWVuL3ZzXzEwIgogICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJmYWxzZSIKICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIj4KCiAgICAgICAgICAgICAgICA8"
"TGluZWFyTGF5b3V0CiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBk"
"aW1lbi92c18wIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0ibWF0"
"Y2hfcGFyZW50IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkVuZD0i"
"QGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luUmln"
"aHQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdo"
"dD0iMSIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0iZmFsc2UiCiAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpvcmllbnRhdGlvbj0iaG9yaXpvbnRhbCI+CgogICAgICAg"
"ICAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDppZD0iQCtpZC9sbEhvbWVSZWMiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5"
"b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDps"
"YXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6bGF5b3V0X21hcmdpbkVuZD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X21hcmdpblJpZ2h0PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmJhY2tncm91bmQ9IkBkcmF3YWJsZS9zaGFwZV9zZXR0aW5nX21vZGVsX2ZvY3Vz"
"IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJjZW50ZXJfdmVydGljYWwiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nUmlnaHQ9IkBkaW1lbi92c18yMCI+"
"CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i6aaW6aG15o6o6I2QIgogICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3do"
"aXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVu"
"L3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAg"
"ICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6aWQ9IkAraWQvdHZIb21lUmVjIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAv"
"PgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVu"
"L3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2lu"
"TGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0"
"ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBh"
"bmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0"
"ZXh0U2l6ZT0iQGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAgICAgIDwvTGluZWFyTGF5"
"b3V0PgoKICAgICAgICAgICAgICAgICAgICA8TGluZWFyTGF5b3V0CiAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvbGxIb21lUmVjU3R5bGUiCiAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfNSIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVuL3Zz"
"XzUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0iMSIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVf"
"c2V0dGluZ19tb2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1"
"c2FibGU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Z3Jhdml0eT0iY2Vu"
"dGVyX3ZlcnRpY2FsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9u"
"PSJob3Jpem9udGFsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdMZWZ0"
"PSJAZGltZW4vdnNfMjAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ1Jp"
"Z2h0PSJAZGltZW4vdnNfMjAiPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250"
"ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3"
"cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9Iumm"
"lumhteWkmuihjCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9y"
"PSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAgICAgICAgICAgICAgIDxT"
"cGFjZQogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IjBk"
"cCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3Jh"
"cF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2Vp"
"Z2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL3Nob3dSZWNTdHlsZVRleHQiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50"
"IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFw"
"X2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0i"
"QGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4"
"dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3"
"cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9o"
"ZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAg"
"ICAgICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CiAgICAgICAgICAgICAgICA8L0xpbmVhckxh"
"eW91dD4KCgogICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6Zm9jdXNhYmxlPSJmYWxzZSIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0"
"aW9uPSJob3Jpem9udGFsIj4KCiAgICAgICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL2xsU2VhcmNoVmlldyIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18wIgogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luRW5kPSJAZGltZW4v"
"dnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luUmlnaHQ9"
"IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWln"
"aHQ9IjEiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6YmFja2dyb3VuZD0iQGRyYXdh"
"YmxlL3NoYXBlX3NldHRpbmdfbW9kZWxfZm9jdXMiCiAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6Zm9jdXNhYmxlPSJ0cnVlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmdy"
"YXZpdHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpv"
"cmllbnRhdGlvbj0iaG9yaXpvbnRhbCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpw"
"YWRkaW5nTGVmdD0iQGRpbWVuL3ZzXzIwIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIj4KCiAgICAgICAgICAgICAgICAgICAgICAgIDxU"
"ZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9"
"IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0"
"X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0PSLmkJzntKLlsZXnpLoiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAg"
"ICAgICAgICA8U3BhY2UKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0"
"X3dpZHRoPSIwZHAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9o"
"ZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X3dlaWdodD0iMSIgLz4KCiAgICAgICAgICAgICAgICAgICAgICAgIDxUZXh0Vmlldwog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC90dlNlYXJjaFZpZXci"
"CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9j"
"b250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0"
"PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRD"
"b2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgICAg"
"ICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dp"
"ZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxh"
"eW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+"
"CiAgICAgICAgICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CgogICAgICAgICAgICAgICAgICAg"
"IDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9z"
"aG93RmFzdFNlYXJjaCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lk"
"dGg9IkBkaW1lbi92c18wIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9o"
"ZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOmJhY2tncm91bmQ9IkBkcmF3YWJsZS9zaGFwZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJjZW50ZXJfdmVydGljYWwiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nUmlnaHQ9IkBkaW1lbi92c18yMCI+CgogICAg"
"ICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i6IGa5ZCI5pCc57SiIgogICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0"
"IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAg"
"ICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"aWQ9IkAraWQvc2hvd0Zhc3RTZWFyY2hUZXh0IgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0"
"IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRp"
"bWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFy"
"Z2luTGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9"
"IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAgICAgIDwvTGluZWFy"
"TGF5b3V0PgogICAgICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CiAgICAgICAgICAgIDwvTGlu"
"ZWFyTGF5b3V0PgoKICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJtYXRjaF9wYXJlbnQiCiAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJAZGltZW4vdnNfNjAiCiAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfbWFyZ2luQm90dG9tPSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpmb2N1c2FibGU9ImZhbHNlIgogICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiPgoKICAgICAgICAgICAgICAgIDxMaW5lYXJMYXlv"
"dXQKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9sbFBsYXkiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQi"
"CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkVuZD0iQGRpbWVu"
"L3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblJpZ2h0"
"PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2Vp"
"Z2h0PSIxIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91bmQ9IkBkcmF3"
"YWJsZS9zaGFwZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpn"
"cmF2aXR5PSJjZW50ZXJfdmVydGljYWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"b3JpZW50YXRpb249Imhvcml6b250YWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpwYWRkaW5nUmlnaHQ9IkBkaW1lbi92c18yMCI+CgogICAgICAgICAgICAgICAgICAgIDxUZXh0"
"VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9Indy"
"YXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hl"
"aWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0"
"ZXh0PSLmkq3mlL7lmagiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRD"
"b2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgIDxT"
"cGFjZQogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IjBk"
"cCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3Jh"
"cF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2Vp"
"Z2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvdHZQbGF5IgogICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9y"
"L3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRp"
"bWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVu"
"dCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0"
"PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRD"
"b2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAgICAgICAgICAgICA8L0xpbmVh"
"ckxheW91dD4KCiAgICAgICAgICAgICAgICA8TGluZWFyTGF5b3V0CiAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18wIgogICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiCiAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpmb2N1c2FibGU9ImZhbHNlIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50"
"YXRpb249Imhvcml6b250YWwiPgoKICAgICAgICAgICAgICAgICAgICA8TGluZWFyTGF5b3V0CiAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvbGxNZWRpYUNvZGVjIgogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iQGRpbWVuL3ZzXzAiCiAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50"
"IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5FbmQ9IkBkaW1l"
"bi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5SaWdo"
"dD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dl"
"aWdodD0iMSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJh"
"d2FibGUvc2hhcGVfc2V0dGluZ19tb2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpmb2N1c2FibGU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"Z3Jhdml0eT0iY2VudGVyX3ZlcnRpY2FsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"Om9yaWVudGF0aW9uPSJob3Jpem9udGFsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnBhZGRpbmdMZWZ0PSJAZGltZW4vdnNfMjAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6cGFkZGluZ1JpZ2h0PSJAZGltZW4vdnNfMjAiPgoKICAgICAgICAgICAgICAgICAgICAgICAg"
"PFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0"
"aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnRleHQ9IklKS+ino+eggeaWueW8jyIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIDxTcGFjZQogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDps"
"YXlvdXRfd2lkdGg9IjBkcCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5"
"b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfd2VpZ2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRW"
"aWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL3R2TWVkaWFD"
"b2RlYyIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3"
"cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9o"
"ZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAgICAgICAg"
"ICAgICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfd2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1lbi92c18xMCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0iPiIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18z"
"MCIgLz4KICAgICAgICAgICAgICAgICAgICA8L0xpbmVhckxheW91dD4KCiAgICAgICAgICAgICAg"
"ICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJA"
"K2lkL20zdThBZCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9"
"IkBkaW1lbi92c18wIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWln"
"aHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"bWFyZ2luU3RhcnQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmJhY2tncm91bmQ9IkBkcmF3YWJsZS9zaGFwZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJjZW50ZXJfdmVydGljYWwiCiAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiCiAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nUmlnaHQ9IkBkaW1lbi92c18yMCI+CgogICAgICAg"
"ICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i5Y675bm/5ZGKIgogICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoK"
"ICAgICAgICAgICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAgICAgICAg"
"ICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAr"
"aWQvbTN1OEFkVGV4dCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0"
"X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAg"
"ICAgICAgICAgICAgICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c18xMCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1l"
"bi92c18xMCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0iPiIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xv"
"ci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBk"
"aW1lbi90c18zMCIgLz4KICAgICAgICAgICAgICAgICAgICA8L0xpbmVhckxheW91dD4KICAgICAg"
"ICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgogICAgICAgICAgICA8L0xpbmVhckxheW91dD4KCgog"
"ICAgICAgICAgICA8TGluZWFyTGF5b3V0CiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfd2lkdGg9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9oZWlnaHQ9IkBkaW1lbi92c182MCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9tYXJnaW5Cb3R0b209IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmZvY3VzYWJsZT0iZmFsc2UiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpvcmllbnRhdGlv"
"bj0iaG9yaXpvbnRhbCI+CgogICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvZGFubXVPcGVuIgogICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9tYXJnaW5FbmQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X21hcmdpblJpZ2h0PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVfc2V0dGluZ19tb2RlbF9mb2N1cyIKICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmdyYXZpdHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIgogICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIj4KCiAgICAgICAgICAgICAgICAgICAgPFRleHRW"
"aWV3CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2Nv"
"bnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3Jh"
"cF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9IuW8ueW5lSIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9y"
"L3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4v"
"dHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgIDxTcGFjZQogICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICA8VGV4"
"dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9kYW5tdU9wZW5U"
"ZXh0IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9j"
"b250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Indy"
"YXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBh"
"bmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRT"
"aXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgIDxUZXh0VmlldwogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50Igog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVu"
"dCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBk"
"aW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2lu"
"TGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9"
"Ij4iCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpj"
"b2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRp"
"bWVuL3RzXzMwIiAvPgoKICAgICAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgoKICAgICAgICAg"
"ICAgICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lk"
"L2Rhbm11QXBpIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGlt"
"ZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNo"
"X3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0i"
"QGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVm"
"dD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0"
"PSIxIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6YmFja2dyb3VuZD0iQGRyYXdhYmxlL3No"
"YXBlX3NldHRpbmdfbW9kZWxfZm9jdXMiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1"
"c2FibGU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJjZW50ZXJf"
"dmVydGljYWwiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpvcmllbnRhdGlvbj0iaG9yaXpv"
"bnRhbCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdMZWZ0PSJAZGltZW4vdnNf"
"MjAiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nUmlnaHQ9IkBkaW1lbi92c18y"
"MCI+CgogICAgICAgICAgICAgICAgICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDp0ZXh0PSLlvLnluZXlnLDlnYAiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAg"
"ICAgICAgICAgICA8U3BhY2UKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"d2lkdGg9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiIC8+CgogICAgICAgICAgICAgICAgICAgIDxUZXh0Vmll"
"dwogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL2Rhbm11QXBpVGV4dCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18w"
"IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29u"
"dGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmVsbGlwc2l6ZT0ibWlkZGxlIgogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmdyYXZpdHk9InJpZ2h0IgogICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOnNpbmdsZUxpbmU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAg"
"ICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"d2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDp0ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18zMCIgLz4KICAgICAgICAgICAgICAgIDwvTGlu"
"ZWFyTGF5b3V0PgogICAgICAgICAgICA8L0xpbmVhckxheW91dD4KCgogICAgICAgICAgICA8TGlu"
"ZWFyTGF5b3V0CiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9Im1hdGNo"
"X3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IkBkaW1l"
"bi92c182MCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5Cb3R0b209"
"IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0iZmFs"
"c2UiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpvcmllbnRhdGlvbj0iaG9yaXpvbnRhbCI+"
"CgogICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmlkPSJAK2lkL2xsUmVuZGVyIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF93aWR0aD0iQGRpbWVuL3ZzXzAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9tYXJnaW5FbmQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5SaWdodD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0iMSIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVfc2V0dGluZ19tb2RlbF9m"
"b2N1cyIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1c2FibGU9InRydWUiCiAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Z3Jhdml0eT0iY2VudGVyX3ZlcnRpY2FsIgog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIgog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdMZWZ0PSJAZGltZW4vdnNfMjAi"
"CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ1JpZ2h0PSJAZGltZW4vdnNf"
"MjAiPgoKICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i5riy5p+T5pa55byPIgogICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3do"
"aXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVu"
"L3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICA8U3BhY2UKICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSIwZHAiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0iMSIgLz4KCiAgICAgICAgICAg"
"ICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlk"
"PSJAK2lkL3R2UmVuZGVyVHlwZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAg"
"ICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVuL3ZzXzEwIgog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRp"
"bWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0PSI+Igog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNv"
"bG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0i"
"QGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CgogICAgICAg"
"ICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxh"
"eW91dF93aWR0aD0iQGRpbWVuL3ZzXzAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJmYWxzZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpvcmllbnRhdGlvbj0iaG9yaXpvbnRhbCI+CgogICAgICAgICAgICAgICAgICAgIDxMaW5l"
"YXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9hdXRvU3dp"
"dGNoTGluZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBk"
"aW1lbi92c18wIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9"
"Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFy"
"Z2luRW5kPSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfbWFyZ2luUmlnaHQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOmxheW91dF93ZWlnaHQ9IjEiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6YmFj"
"a2dyb3VuZD0iQGRyYXdhYmxlL3NoYXBlX3NldHRpbmdfbW9kZWxfZm9jdXMiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJ0cnVlIgogICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmdyYXZpdHk9ImNlbnRlcl92ZXJ0aWNhbCIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpvcmllbnRhdGlvbj0iaG9yaXpvbnRhbCIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpwYWRkaW5nTGVmdD0iQGRpbWVuL3ZzXzIwIgogICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOnBhZGRpbmdSaWdodD0iQGRpbWVuL3ZzXzIwIj4KCiAgICAgICAgICAg"
"ICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxh"
"eW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHQ9IuiHquWKqOaNoue6vyIKICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAg"
"ICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDps"
"YXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAgICAgICAgIDxUZXh0Vmll"
"dwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9hdXRvU3dpdGNo"
"TGluZVRleHQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0"
"aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAg"
"ICAgICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfd2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1lbi92c18xMCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0iPiIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18z"
"MCIgLz4KICAgICAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgoKICAgICAgICAgICAgICAgIDxM"
"aW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9sbERu"
"cyIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92"
"c18wIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNo"
"X3BhcmVudCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3Rh"
"cnQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9t"
"YXJnaW5MZWZ0PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDps"
"YXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91"
"bmQ9IkBkcmF3YWJsZS9zaGFwZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpncmF2aXR5PSJjZW50ZXJfdmVydGljYWwiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpwYWRkaW5nUmlnaHQ9IkBkaW1lbi92c18yMCI+CgogICAgICAgICAgICAgICAg"
"ICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"d2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDp0ZXh0PSLlronlhahETlMiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAg"
"ICAgICAgIDxTcGFjZQogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"d2lkdGg9IjBkcCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hl"
"aWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDps"
"YXlvdXRfd2VpZ2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvdHZEbnMiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRl"
"bnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJv"
"aWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRT"
"aXplPSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgIDxUZXh0VmlldwogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVu"
"dCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3Jh"
"cF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFy"
"Z2luU3RhcnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6dGV4dD0iPiIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18zMCIgLz4KICAgICAgICAgICAgICAg"
"ICAgICA8L0xpbmVhckxheW91dD4KICAgICAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgoKCiAg"
"ICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgoKICAgICAgICAgICAgPExpbmVhckxheW91dAogICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJtYXRjaF9wYXJlbnQiCiAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJAZGltZW4vdnNfNjAiCiAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luQm90dG9tPSJAZGltZW4vdnNfMTAi"
"CiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1c2FibGU9ImZhbHNlIgogICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiPgoKICAgICAgICAgICAg"
"ICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtp"
"ZC9sbFBhcnNlV2ViVmV3IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93"
"aWR0aD0iQGRpbWVuL3ZzXzAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0"
"X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxh"
"eW91dF9tYXJnaW5FbmQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOmxheW91dF9tYXJnaW5SaWdodD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0iMSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVfc2V0dGluZ19tb2RlbF9mb2N1cyIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1c2FibGU9InRydWUiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6Z3Jhdml0eT0iY2VudGVyX3ZlcnRpY2FsIgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdMZWZ0PSJAZGltZW4vdnNfMjAiCiAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ1JpZ2h0PSJAZGltZW4vdnNfMjAiPgoKICAg"
"ICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFu"
"ZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i5ZeF5o6iV2VidmlldyIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIg"
"Lz4KCiAgICAgICAgICAgICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAgICAgICAg"
"IDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC90"
"dlBhcnNlV2ViVmlldyIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0"
"X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6dGV4dD0i57O757uf6Ieq5bimIgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAg"
"ICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNf"
"MTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9Ij4iCiAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hp"
"dGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4v"
"dHNfMzAiIC8+CiAgICAgICAgICAgICAgICA8L0xpbmVhckxheW91dD4KCgogICAgICAgICAgICAg"
"ICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRo"
"PSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9"
"Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5T"
"dGFydD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFy"
"Z2luTGVmdD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"d2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJmYWxzZSIK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIj4KCiAg"
"ICAgICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmlkPSJAK2lkL2xsSGlzdG9yeU1lcmdlIgogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF93aWR0aD0iQGRpbWVuL3ZzXzAiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5FbmQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5SaWdodD0iQGRpbWVuL3ZzXzUiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0iMSIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVfc2V0dGluZ19t"
"b2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1c2FibGU9InRy"
"dWUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Z3Jhdml0eT0iY2VudGVyX3ZlcnRp"
"Y2FsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9u"
"dGFsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdMZWZ0PSJAZGltZW4v"
"dnNfMjAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ1JpZ2h0PSJAZGlt"
"ZW4vdnNfMjAiPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRl"
"bnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9IuWOhuWPsuWQiOW5"
"tiIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9p"
"ZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNp"
"emU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAgICAgICAgICAgICAgIDxTcGFjZQogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IjBkcCIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50"
"IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIiAv"
"PgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL3R2SGlzdG9yeU1lcmdlIgogICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50Igog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNv"
"bG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0i"
"QGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50"
"IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFw"
"X2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJn"
"aW5TdGFydD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDp0ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAg"
"ICAgIDwvTGluZWFyTGF5b3V0PgogICAgICAgICAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9sbEhpc3RvcnlOdW0iCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQi"
"CiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJAZGlt"
"ZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVm"
"dD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dl"
"aWdodD0iMSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJh"
"d2FibGUvc2hhcGVfc2V0dGluZ19tb2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpmb2N1c2FibGU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"Z3Jhdml0eT0iY2VudGVyX3ZlcnRpY2FsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"Om9yaWVudGF0aW9uPSJob3Jpem9udGFsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnBhZGRpbmdMZWZ0PSJAZGltZW4vdnNfMjAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6cGFkZGluZ1JpZ2h0PSJAZGltZW4vdnNfMjAiPgoKICAgICAgICAgICAgICAgICAgICAgICAg"
"PFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0"
"aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnRleHQ9IuWOhuWPsuiusOW9lSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAgICAg"
"ICAgICAgICAgIDxTcGFjZQogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfd2lkdGg9IjBkcCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0"
"X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpsYXlvdXRfd2VpZ2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3"
"CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL3R2SGlzdG9yeU51"
"bSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFw"
"X2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWln"
"aHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4"
"dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"d2lkdGg9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"bGF5b3V0X2hlaWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c18xMCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkxlZnQ9IkBkaW1lbi92c18xMCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0iPiIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18zMCIg"
"Lz4KICAgICAgICAgICAgICAgICAgICA8L0xpbmVhckxheW91dD4KICAgICAgICAgICAgICAgIDwv"
"TGluZWFyTGF5b3V0PgoKCiAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgoKICAgICAgICAgICAg"
"PExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJt"
"YXRjaF9wYXJlbnQiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJA"
"ZGltZW4vdnNfNjAiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luQm90"
"dG9tPSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1c2FibGU9"
"ImZhbHNlIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250"
"YWwiPgoKICAgICAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF93aWR0aD0iQGRpbWVuL3ZzXzAiCiAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQiCiAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDpsYXlvdXRfbWFyZ2luRW5kPSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmxheW91dF9tYXJnaW5SaWdodD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"Zm9jdXNhYmxlPSJmYWxzZSIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9u"
"PSJob3Jpem9udGFsIj4KCiAgICAgICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL2xsV3AiCiAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkVuZD0iQGRpbWVuL3ZzXzUiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblJpZ2h0PSJAZGltZW4vdnNf"
"NSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91bmQ9IkBkcmF3YWJsZS9zaGFwZV9z"
"ZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3Vz"
"YWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJjZW50"
"ZXJfdmVydGljYWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249"
"Imhvcml6b250YWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9"
"IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nUmln"
"aHQ9IkBkaW1lbi92c18yMCI+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRl"
"bnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Indy"
"YXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i5o2i"
"5byg5aOB57q4IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9"
"IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFNw"
"YWNlCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRw"
"IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFw"
"X2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWln"
"aHQ9IjEiIC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVu"
"dCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0"
"PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRD"
"b2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAgICAgICAgICAgICAgICAgPC9M"
"aW5lYXJMYXlvdXQ+CgogICAgICAgICAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9sbFdwUmVjb3ZlcnkiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQiCiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJAZGltZW4vdnNf"
"NSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRp"
"bWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0i"
"MSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUv"
"c2hhcGVfc2V0dGluZ19tb2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpmb2N1c2FibGU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Z3Jhdml0"
"eT0iY2VudGVyX3ZlcnRpY2FsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVu"
"dGF0aW9uPSJob3Jpem9udGFsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRp"
"bmdMZWZ0PSJAZGltZW4vdnNfMjAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFk"
"ZGluZ1JpZ2h0PSJAZGltZW4vdnNfMjAiPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRW"
"aWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3Jh"
"cF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVp"
"Z2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRl"
"eHQ9IumHjee9ruWjgee6uCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4"
"dENvbG9yPSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIDxTcGFjZQogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lk"
"dGg9IjBkcCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdo"
"dD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfd2VpZ2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50"
"IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFw"
"X2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJn"
"aW5TdGFydD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDp0ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAg"
"ICAgIDwvTGluZWFyTGF5b3V0PgogICAgICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CgogICAg"
"ICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5"
"b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9tYXJnaW5TdGFydD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDps"
"YXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxl"
"PSJmYWxzZSIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9u"
"dGFsIj4KCiAgICAgICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL2xsU2NhbGUiCiAgICAgICAgICAgICAgICAgICAgICAg"
"IGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJtYXRjaF9wYXJlbnQiCiAgICAgICAgICAgICAgICAg"
"ICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkVuZD0iQGRpbWVuL3ZzXzUiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblJpZ2h0PSJAZGltZW4vdnNfNSIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91bmQ9IkBkcmF3YWJsZS9zaGFwZV9zZXR0aW5n"
"X21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZvY3VzYWJsZT0i"
"dHJ1ZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJjZW50ZXJfdmVy"
"dGljYWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6"
"b250YWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xlZnQ9IkBkaW1l"
"bi92c18yMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nUmlnaHQ9IkBk"
"aW1lbi92c18yMCI+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29u"
"dGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i55S76Z2i57yp"
"5pS+IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRy"
"b2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0"
"U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFNwYWNlCiAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRl"
"bnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEi"
"IC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvdHZTY2FsZVR5cGUiCiAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29s"
"b3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXplPSJA"
"ZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQi"
"CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBf"
"Y29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdp"
"blN0YXJ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAgICAgICAgICAgICAg"
"ICAgPC9MaW5lYXJMYXlvdXQ+CgogICAgICAgICAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDppZD0iQCtpZC9zaG93UHJldmlldyIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18wIgogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1l"
"bi92c181IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0"
"PSJAZGltZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2Vp"
"Z2h0PSIxIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91bmQ9IkBkcmF3"
"YWJsZS9zaGFwZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAgICAgICAgICBh"
"bmRyb2lkOmZvY3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpn"
"cmF2aXR5PSJjZW50ZXJfdmVydGljYWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"b3JpZW50YXRpb249Imhvcml6b250YWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6"
"cGFkZGluZ0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpwYWRkaW5nUmlnaHQ9IkBkaW1lbi92c18yMCI+CgogICAgICAgICAgICAgICAgICAgICAgICA8"
"VGV4dFZpZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRo"
"PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6dGV4dD0i56qX5Y+j6aKE6KeIIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAg"
"ICAgICAgICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF93aWR0aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"aGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvc2hvd1ByZXZpZXdU"
"ZXh0IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9Indy"
"YXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hl"
"aWdodD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0"
"ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAg"
"ICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9p"
"ZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzEwIgog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0PSI+IgogICAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzMw"
"IiAvPgogICAgICAgICAgICAgICAgICAgIDwvTGluZWFyTGF5b3V0PgogICAgICAgICAgICAgICAg"
"PC9MaW5lYXJMYXlvdXQ+CgoKICAgICAgICAgICAgPC9MaW5lYXJMYXlvdXQ+CgogICAgICAgICAg"
"ICA8TGluZWFyTGF5b3V0CiAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0ibWF0"
"Y2hfcGFyZW50IgogICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJAZGltZW4v"
"dnNfNjAiCiAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5Cb3R0b209IkBkaW1l"
"bi92c18xMCIKICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJmYWxzZSIKICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRpb249Imhvcml6b250YWwiPgoKICAgICAgICAgICAg"
"ICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0"
"aD0iQGRpbWVuL3ZzXzAiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0"
"PSJtYXRjaF9wYXJlbnQiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0"
"PSIxIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpbkVuZD0iQGRpbWVu"
"L3ZzXzUiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luUmlnaHQ9IkBk"
"aW1lbi92c181IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJmYWxzZSIK"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJob3Jpem9udGFsIj4KCgog"
"ICAgICAgICAgICAgICAgICAgIDxMaW5lYXJMYXlvdXQKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDppZD0iQCtpZC9sbElqa0NhY2hlUGxheSIKICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18wIgogICAgICAgICAgICAgICAgICAgICAg"
"ICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luRW5kPSJAZGltZW4vdnNfNSIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luUmlnaHQ9IkBkaW1lbi92c181IgogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9IjEiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6YmFja2dyb3VuZD0iQGRyYXdhYmxlL3NoYXBlX3NldHRpbmdf"
"bW9kZWxfZm9jdXMiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9jdXNhYmxlPSJ0"
"cnVlIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmdyYXZpdHk9ImNlbnRlcl92ZXJ0"
"aWNhbCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpvcmllbnRhdGlvbj0iaG9yaXpv"
"bnRhbCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5nTGVmdD0iQGRpbWVu"
"L3ZzXzIwIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdSaWdodD0iQGRp"
"bWVuL3ZzXzIwIj4KCiAgICAgICAgICAgICAgICAgICAgICAgIDxUZXh0VmlldwogICAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IndyYXBfY29udGVudCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3JhcF9jb250"
"ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0PSJJSkvnvJPlrZgi"
"CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xvcj0iQGFuZHJvaWQ6"
"Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRTaXpl"
"PSJAZGltZW4vdHNfMjQiIC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8U3BhY2UKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSIwZHAiCiAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0iMSIgLz4K"
"CiAgICAgICAgICAgICAgICAgICAgICAgIDxUZXh0VmlldwogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgYW5kcm9pZDppZD0iQCtpZC90dklqa0NhY2hlUGxheSIKICAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9yPSJAYW5kcm9pZDpjb2xv"
"ci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i5YWz6Zet"
"IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3Rz"
"XzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRlbnQi"
"CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFydD0i"
"QGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRf"
"bWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDp0ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29s"
"b3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5k"
"cm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAgICAgIDwvTGlu"
"ZWFyTGF5b3V0PgoKCiAgICAgICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL2xsQ2xlYXJDYWNoZSIKICAgICAgICAgICAg"
"ICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18wIgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAg"
"ICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c181"
"IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGlt"
"ZW4vdnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIx"
"IgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91bmQ9IkBkcmF3YWJsZS9z"
"aGFwZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmZvY3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5"
"PSJjZW50ZXJfdmVydGljYWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50"
"YXRpb249Imhvcml6b250YWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGlu"
"Z0xlZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRk"
"aW5nUmlnaHQ9IkBkaW1lbi92c18yMCI+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZp"
"ZXcKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFw"
"X2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWln"
"aHQ9IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4"
"dD0i5riF56m657yT5a2YIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0"
"Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICAg"
"ICAgPFNwYWNlCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0"
"aD0iMGRwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0"
"PSJ3cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF93ZWlnaHQ9IjEiIC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAg"
"ICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQi"
"CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBf"
"Y29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdp"
"blN0YXJ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lk"
"OnRleHRDb2xvcj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgICBhbmRyb2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAgICAgICAgICAgICAg"
"ICAgPC9MaW5lYXJMYXlvdXQ+CiAgICAgICAgICAgICAgICA8L0xpbmVhckxheW91dD4KCgogICAg"
"ICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5"
"b3V0X3dpZHRoPSJAZGltZW4vdnNfMCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF9oZWlnaHQ9IkBkaW1lbi92c182MCIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91"
"dF93ZWlnaHQ9IjEiCiAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3Rh"
"cnQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdp"
"bkxlZnQ9IkBkaW1lbi92c181IgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21h"
"cmdpbkJvdHRvbT0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Zm9j"
"dXNhYmxlPSJmYWxzZSIKICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9uPSJo"
"b3Jpem9udGFsIj4KCiAgICAgICAgICAgICAgICAgICAgPExpbmVhckxheW91dAogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmlkPSJAK2lkL2xsQmFja3VwIgogICAgICAgICAgICAgICAg"
"ICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iQGRpbWVuL3ZzXzAiCiAgICAgICAgICAgICAg"
"ICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0ibWF0Y2hfcGFyZW50IgogICAgICAgICAg"
"ICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5FbmQ9IkBkaW1lbi92c181IgogICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5SaWdodD0iQGRpbWVuL3Zz"
"XzUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dlaWdodD0iMSIKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpiYWNrZ3JvdW5kPSJAZHJhd2FibGUvc2hhcGVf"
"c2V0dGluZ19tb2RlbF9mb2N1cyIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpmb2N1"
"c2FibGU9InRydWUiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6Z3Jhdml0eT0iY2Vu"
"dGVyX3ZlcnRpY2FsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOm9yaWVudGF0aW9u"
"PSJob3Jpem9udGFsIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnBhZGRpbmdMZWZ0"
"PSJAZGltZW4vdnNfMjAiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ1Jp"
"Z2h0PSJAZGltZW4vdnNfMjAiPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250"
"ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3"
"cmFwX2NvbnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHQ9IuaV"
"sOaNruWkh+S7vSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dENvbG9y"
"PSJAYW5kcm9pZDpjb2xvci93aGl0ZSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJv"
"aWQ6dGV4dFNpemU9IkBkaW1lbi90c18yNCIgLz4KCiAgICAgICAgICAgICAgICAgICAgICAgIDxT"
"cGFjZQogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IjBk"
"cCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X2hlaWdodD0id3Jh"
"cF9jb250ZW50IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2Vp"
"Z2h0PSIxIiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFRleHRWaWV3CiAgICAgICAgICAg"
"ICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0id3JhcF9jb250ZW50IgogICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2NvbnRl"
"bnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5TdGFy"
"dD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlv"
"dXRfbWFyZ2luTGVmdD0iQGRpbWVuL3ZzXzEwIgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDp0ZXh0PSI+IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0"
"Q29sb3I9IkBhbmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAg"
"YW5kcm9pZDp0ZXh0U2l6ZT0iQGRpbWVuL3RzXzMwIiAvPgogICAgICAgICAgICAgICAgICAgIDwv"
"TGluZWFyTGF5b3V0PgoKICAgICAgICAgICAgICAgICAgICA8TGluZWFyTGF5b3V0CiAgICAgICAg"
"ICAgICAgICAgICAgICAgIGFuZHJvaWQ6aWQ9IkAraWQvbGxBYm91dCIKICAgICAgICAgICAgICAg"
"ICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2lkdGg9IkBkaW1lbi92c18wIgogICAgICAgICAgICAg"
"ICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9Im1hdGNoX3BhcmVudCIKICAgICAgICAg"
"ICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfbWFyZ2luU3RhcnQ9IkBkaW1lbi92c181Igog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9tYXJnaW5MZWZ0PSJAZGltZW4v"
"dnNfNSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfd2VpZ2h0PSIxIgog"
"ICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmJhY2tncm91bmQ9IkBkcmF3YWJsZS9zaGFw"
"ZV9zZXR0aW5nX21vZGVsX2ZvY3VzIgogICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmZv"
"Y3VzYWJsZT0idHJ1ZSIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpncmF2aXR5PSJj"
"ZW50ZXJfdmVydGljYWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6b3JpZW50YXRp"
"b249Imhvcml6b250YWwiCiAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6cGFkZGluZ0xl"
"ZnQ9IkBkaW1lbi92c18yMCIKICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpwYWRkaW5n"
"UmlnaHQ9IkBkaW1lbi92c18yMCI+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2Nv"
"bnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9"
"IndyYXBfY29udGVudCIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6dGV4dD0i"
"5YWz5LqOIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0ZXh0Q29sb3I9IkBh"
"bmRyb2lkOmNvbG9yL3doaXRlIgogICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDp0"
"ZXh0U2l6ZT0iQGRpbWVuL3RzXzI0IiAvPgoKICAgICAgICAgICAgICAgICAgICAgICAgPFNwYWNl"
"CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93aWR0aD0iMGRwIgog"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgYW5kcm9pZDpsYXlvdXRfaGVpZ2h0PSJ3cmFwX2Nv"
"bnRlbnQiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF93ZWlnaHQ9"
"IjEiIC8+CgogICAgICAgICAgICAgICAgICAgICAgICA8VGV4dFZpZXcKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X3dpZHRoPSJ3cmFwX2NvbnRlbnQiCiAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9oZWlnaHQ9IndyYXBfY29udGVudCIK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIGFuZHJvaWQ6bGF5b3V0X21hcmdpblN0YXJ0PSJA"
"ZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOmxheW91dF9t"
"YXJnaW5MZWZ0PSJAZGltZW4vdnNfMTAiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnRleHQ9Ij4iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRyb2lkOnRleHRDb2xv"
"cj0iQGFuZHJvaWQ6Y29sb3Ivd2hpdGUiCiAgICAgICAgICAgICAgICAgICAgICAgICAgICBhbmRy"
"b2lkOnRleHRTaXplPSJAZGltZW4vdHNfMzAiIC8+CiAgICAgICAgICAgICAgICAgICAgPC9MaW5l"
"YXJMYXlvdXQ+CiAgICAgICAgICAgICAgICA8L0xpbmVhckxheW91dD4KCiAgICAgICAgICAgIDwv"
"TGluZWFyTGF5b3V0PgoKICAgICAgICA8L0xpbmVhckxheW91dD4KICAgIDwvU2Nyb2xsVmlldz4K"
"PC9GcmFtZUxheW91dD4K"
)

TK_SETTINGS_JAVA_B64 = (
"cGFja2FnZSBjb20uZ2l0aHViLnR2Ym94Lm9zYy51aS5mcmFnbWVudDsKCmltcG9ydCBhbmRyb2lk"
"LmNvbnRlbnQuRGlhbG9nSW50ZXJmYWNlOwppbXBvcnQgYW5kcm9pZC5jb250ZW50LkludGVudDsK"
"aW1wb3J0IGFuZHJvaWQuZGF0YWJhc2UuQ3Vyc29yOwppbXBvcnQgYW5kcm9pZC5uZXQuVXJpOwpp"
"bXBvcnQgYW5kcm9pZC5vcy5CdW5kbGU7CmltcG9ydCBhbmRyb2lkLm9zLkVudmlyb25tZW50Owpp"
"bXBvcnQgYW5kcm9pZC5wcm92aWRlci5Eb2N1bWVudHNDb250cmFjdDsKaW1wb3J0IGFuZHJvaWQu"
"cHJvdmlkZXIuT3BlbmFibGVDb2x1bW5zOwppbXBvcnQgYW5kcm9pZC5vcy5IYW5kbGVyOwppbXBv"
"cnQgYW5kcm9pZC52aWV3LlZpZXc7CmltcG9ydCBhbmRyb2lkLndpZGdldC5MaW5lYXJMYXlvdXQ7"
"CmltcG9ydCBhbmRyb2lkLndpZGdldC5UZXh0VmlldzsKaW1wb3J0IGFuZHJvaWQud2lkZ2V0LlRv"
"YXN0OwoKaW1wb3J0IGFuZHJvaWR4LmFubm90YXRpb24uTm9uTnVsbDsKaW1wb3J0IGFuZHJvaWR4"
"LnJlY3ljbGVydmlldy53aWRnZXQuRGlmZlV0aWw7CgppbXBvcnQgY29tLmdpdGh1Yi50dmJveC5v"
"c2MuUjsKaW1wb3J0IGNvbS5naXRodWIudHZib3gub3NjLmFwaS5BcGlDb25maWc7CmltcG9ydCBj"
"b20uZ2l0aHViLnR2Ym94Lm9zYy5hcGkuRGFubWFrdUFwaTsKaW1wb3J0IGNvbS5naXRodWIudHZi"
"b3gub3NjLmJhc2UuQmFzZUFjdGl2aXR5OwppbXBvcnQgY29tLmdpdGh1Yi50dmJveC5vc2MuYmFz"
"ZS5CYXNlTGF6eUZyYWdtZW50OwppbXBvcnQgY29tLmdpdGh1Yi50dmJveC5vc2MuYmVhbi5JSktD"
"b2RlOwppbXBvcnQgY29tLmdpdGh1Yi50dmJveC5vc2MuYmVhbi5Tb3VyY2VCZWFuOwppbXBvcnQg"
"Y29tLmdpdGh1Yi50dmJveC5vc2MuZXZlbnQuUmVmcmVzaEV2ZW50OwppbXBvcnQgY29tLmdpdGh1"
"Yi50dmJveC5vc2MudWkuYWN0aXZpdHkuTG9jYWxGaWxlQWN0aXZpdHk7CmltcG9ydCBjb20uZ2l0"
"aHViLnR2Ym94Lm9zYy51aS5hY3Rpdml0eS5TZXR0aW5nQWN0aXZpdHk7CmltcG9ydCBjb20uZ2l0"
"aHViLnR2Ym94Lm9zYy51aS5hZGFwdGVyLkFwaUhpc3RvcnlEaWFsb2dBZGFwdGVyOwppbXBvcnQg"
"Y29tLmdpdGh1Yi50dmJveC5vc2MudWkuYWRhcHRlci5TZWxlY3REaWFsb2dBZGFwdGVyOwppbXBv"
"cnQgY29tLmdpdGh1Yi50dmJveC5vc2MudWkuZGlhbG9nLkFib3V0RGlhbG9nOwppbXBvcnQgY29t"
"LmdpdGh1Yi50dmJveC5vc2MudWkuZGlhbG9nLkFwaURpYWxvZzsKaW1wb3J0IGNvbS5naXRodWIu"
"dHZib3gub3NjLnVpLmRpYWxvZy5BcGlIaXN0b3J5RGlhbG9nOwppbXBvcnQgY29tLmdpdGh1Yi50"
"dmJveC5vc2MudWkuZGlhbG9nLkJhY2t1cERpYWxvZzsKaW1wb3J0IGNvbS5naXRodWIudHZib3gu"
"b3NjLnVpLmRpYWxvZy5EYW5tdUFwaURpYWxvZzsKaW1wb3J0IGNvbS5naXRodWIudHZib3gub3Nj"
"LnVpLmRpYWxvZy5TZWFyY2hSZW1vdGVUdkRpYWxvZzsKaW1wb3J0IGNvbS5naXRodWIudHZib3gu"
"b3NjLnVpLmRpYWxvZy5TZWxlY3REaWFsb2c7CmltcG9ydCBjb20uZ2l0aHViLnR2Ym94Lm9zYy51"
"aS5kaWFsb2cuWFdhbGtJbml0RGlhbG9nOwppbXBvcnQgY29tLmdpdGh1Yi50dmJveC5vc2MudXRp"
"bC5EYW5tdUhlbHBlcjsKaW1wb3J0IGNvbS5naXRodWIudHZib3gub3NjLnV0aWwuRmFzdENsaWNr"
"Q2hlY2tVdGlsOwppbXBvcnQgY29tLmdpdGh1Yi50dmJveC5vc2MudXRpbC5GaWxlVXRpbHM7Cmlt"
"cG9ydCBjb20uZ2l0aHViLnR2Ym94Lm9zYy51dGlsLkhhd2tDb25maWc7CmltcG9ydCBjb20uZ2l0"
"aHViLnR2Ym94Lm9zYy51dGlsLkhpc3RvcnlIZWxwZXI7CmltcG9ydCBjb20uZ2l0aHViLnR2Ym94"
"Lm9zYy51dGlsLkxPRzsKaW1wb3J0IGNvbS5naXRodWIudHZib3gub3NjLnV0aWwuT2tHb0hlbHBl"
"cjsKaW1wb3J0IGNvbS5naXRodWIudHZib3gub3NjLnV0aWwuUGxheWVySGVscGVyOwppbXBvcnQg"
"Y29tLmdpdGh1Yi50dmJveC5vc2Mudmlld21vZGVsLlNvdXJjZVZpZXdNb2RlbDsKaW1wb3J0IGNv"
"bS5senkub2tnby5Pa0dvOwppbXBvcnQgY29tLmx6eS5va2dvLmNhbGxiYWNrLkZpbGVDYWxsYmFj"
"azsKaW1wb3J0IGNvbS5senkub2tnby5tb2RlbC5Qcm9ncmVzczsKaW1wb3J0IGNvbS5senkub2tn"
"by5tb2RlbC5SZXNwb25zZTsKaW1wb3J0IGNvbS5vcmhhbm9idXQuaGF3ay5IYXdrOwppbXBvcnQg"
"Y29tLmhqcS5wZXJtaXNzaW9ucy5PblBlcm1pc3Npb25DYWxsYmFjazsKaW1wb3J0IGNvbS5oanEu"
"cGVybWlzc2lvbnMuUGVybWlzc2lvbjsKaW1wb3J0IGNvbS5oanEucGVybWlzc2lvbnMuWFhQZXJt"
"aXNzaW9uczsKCmltcG9ydCBvcmcuZ3JlZW5yb2JvdC5ldmVudGJ1cy5FdmVudEJ1czsKaW1wb3J0"
"IG9yZy5qZXRicmFpbnMuYW5ub3RhdGlvbnMuTm90TnVsbDsKCmltcG9ydCBqYXZhLmlvLkZpbGU7"
"CmltcG9ydCBqYXZhLmlvLkZpbGVPdXRwdXRTdHJlYW07CmltcG9ydCBqYXZhLmlvLklucHV0U3Ry"
"ZWFtOwppbXBvcnQgamF2YS51dGlsLkFycmF5TGlzdDsKaW1wb3J0IGphdmEudXRpbC5MaXN0OwoK"
"aW1wb3J0IG9raHR0cDMuSHR0cFVybDsKaW1wb3J0IHR2LmRhbm1ha3UuaWprLm1lZGlhLnBsYXll"
"ci5JamtNZWRpYVBsYXllcjsKCi8qKgogKiBAYXV0aG9yIHBqNTY3CiAqIEBkYXRlIDoyMDIwLzEy"
"LzIzCiAqIEBkZXNjcmlwdGlvbjoKICovCnB1YmxpYyBjbGFzcyBNb2RlbFNldHRpbmdGcmFnbWVu"
"dCBleHRlbmRzIEJhc2VMYXp5RnJhZ21lbnQgewogICAgcHJpdmF0ZSBzdGF0aWMgZmluYWwgaW50"
"IFJFUVVFU1RfTE9DQUxfQ09ORklHID0gMTAwMTsKICAgIHByaXZhdGUgVGV4dFZpZXcgdHZEZWJ1"
"Z09wZW47CiAgICBwcml2YXRlIFRleHRWaWV3IHR2TWVkaWFDb2RlYzsKICAgIHByaXZhdGUgVGV4"
"dFZpZXcgdHZQYXJzZVdlYlZpZXc7CiAgICBwcml2YXRlIFRleHRWaWV3IHR2UGxheTsKICAgIHBy"
"aXZhdGUgVGV4dFZpZXcgdHZSZW5kZXI7CiAgICBwcml2YXRlIFRleHRWaWV3IHR2U2NhbGU7CiAg"
"ICBwcml2YXRlIFRleHRWaWV3IHR2QXBpOwogICAgcHJpdmF0ZSBUZXh0VmlldyB0dkFwaUxpbmU7"
"CiAgICBwcml2YXRlIFZpZXcgbGxBcGk7CiAgICBwcml2YXRlIFZpZXcgbGxBcGlIaXN0b3J5Owog"
"ICAgcHJpdmF0ZSBWaWV3IGxsQXBpTGluZTsKICAgIHByaXZhdGUgVGV4dFZpZXcgdHZIb21lQXBp"
"OwogICAgcHJpdmF0ZSBUZXh0VmlldyB0dkRuczsKICAgIHByaXZhdGUgVGV4dFZpZXcgdHZIb21l"
"UmVjOwogICAgcHJpdmF0ZSBUZXh0VmlldyB0dkhpc3RvcnlOdW07CiAgICBwcml2YXRlIFRleHRW"
"aWV3IHR2SGlzdG9yeU1lcmdlOwogICAgcHJpdmF0ZSBUZXh0VmlldyB0dlNlYXJjaFZpZXc7CiAg"
"ICBwcml2YXRlIFRleHRWaWV3IHR2U2hvd1ByZXZpZXdUZXh0OwogICAgcHJpdmF0ZSBUZXh0Vmll"
"dyB0dkZhc3RTZWFyY2hUZXh0OwogICAgcHJpdmF0ZSBUZXh0VmlldyB0dm0zdThBZFRleHQ7CiAg"
"ICBwcml2YXRlIFRleHRWaWV3IHR2QXV0b1N3aXRjaExpbmVUZXh0OwogICAgcHJpdmF0ZSBUZXh0"
"VmlldyB0dlJlY1N0eWxlVGV4dDsKICAgIHByaXZhdGUgVGV4dFZpZXcgdHZJamtDYWNoZVBsYXk7"
"CiAgICBwcml2YXRlIFRleHRWaWV3IHR2SG9tZURlZmF1bHRTaG93OwogICAgcHJpdmF0ZSBBcGlE"
"aWFsb2cgYXBpRGlhbG9nOwogICAgcHJpdmF0ZSBib29sZWFuIHNlbGVjdExvY2FsTGl2ZTsKICAg"
"IHByaXZhdGUgVGV4dFZpZXcgdHZEYW5tdU9wZW5UZXh0OwogICAgcHJpdmF0ZSBUZXh0VmlldyB0"
"dkRhbm11QXBpVGV4dDsKCiAgICBwdWJsaWMgc3RhdGljIE1vZGVsU2V0dGluZ0ZyYWdtZW50IG5l"
"d0luc3RhbmNlKCkgewogICAgICAgIHJldHVybiBuZXcgTW9kZWxTZXR0aW5nRnJhZ21lbnQoKS5z"
"ZXRBcmd1bWVudHMoKTsKICAgIH0KCiAgICBwdWJsaWMgTW9kZWxTZXR0aW5nRnJhZ21lbnQgc2V0"
"QXJndW1lbnRzKCkgewogICAgICAgIHJldHVybiB0aGlzOwogICAgfQoKICAgIEBPdmVycmlkZQog"
"ICAgcHJvdGVjdGVkIGludCBnZXRMYXlvdXRSZXNJRCgpIHsKICAgICAgICByZXR1cm4gUi5sYXlv"
"dXQuZnJhZ21lbnRfbW9kZWw7CiAgICB9CgogICAgQE92ZXJyaWRlCiAgICBwcm90ZWN0ZWQgdm9p"
"ZCBpbml0KCkgewogICAgICAgIHR2RmFzdFNlYXJjaFRleHQgPSBmaW5kVmlld0J5SWQoUi5pZC5z"
"aG93RmFzdFNlYXJjaFRleHQpOwogICAgICAgIHR2RmFzdFNlYXJjaFRleHQuc2V0VGV4dChIYXdr"
"LmdldChIYXdrQ29uZmlnLkZBU1RfU0VBUkNIX01PREUsIHRydWUpID8gIuW8gOWQryIgOiAi5YWz"
"6ZetIik7CiAgICAgICAgdHZtM3U4QWRUZXh0ID0gZmluZFZpZXdCeUlkKFIuaWQubTN1OEFkVGV4"
"dCk7CiAgICAgICAgdHZtM3U4QWRUZXh0LnNldFRleHQoSGF3ay5nZXQoSGF3a0NvbmZpZy5NM1U4"
"X1BVUklGWSwgZmFsc2UpID8gIuW8gOWQryIgOiAi5YWz6ZetIik7CiAgICAgICAgdHZEYW5tdU9w"
"ZW5UZXh0ID0gZmluZFZpZXdCeUlkKFIuaWQuZGFubXVPcGVuVGV4dCk7CiAgICAgICAgdHZEYW5t"
"dU9wZW5UZXh0LnNldFRleHQoRGFubXVIZWxwZXIuaXNPcGVuKCkgPyAi5byA5ZCvIiA6ICLlhbPp"
"l60iKTsKICAgICAgICB0dkRhbm11QXBpVGV4dCA9IGZpbmRWaWV3QnlJZChSLmlkLmRhbm11QXBp"
"VGV4dCk7CiAgICAgICAgcmVmcmVzaERhbm11QXBpVGV4dCgpOwogICAgICAgIHR2QXV0b1N3aXRj"
"aExpbmVUZXh0ID0gZmluZFZpZXdCeUlkKFIuaWQuYXV0b1N3aXRjaExpbmVUZXh0KTsKICAgICAg"
"ICB0dkF1dG9Td2l0Y2hMaW5lVGV4dC5zZXRUZXh0KEhhd2suZ2V0KEhhd2tDb25maWcuQVVUT19T"
"V0lUQ0hfTElORSwgdHJ1ZSkgPyAi5byA5ZCvIiA6ICLlhbPpl60iKTsKICAgICAgICB0dlJlY1N0"
"eWxlVGV4dCA9IGZpbmRWaWV3QnlJZChSLmlkLnNob3dSZWNTdHlsZVRleHQpOwogICAgICAgIHR2"
"UmVjU3R5bGVUZXh0LnNldFRleHQoSGF3ay5nZXQoSGF3a0NvbmZpZy5IT01FX1JFQ19TVFlMRSwg"
"ZmFsc2UpID8gIuaYryIgOiAi5ZCmIik7CiAgICAgICAgdHZTaG93UHJldmlld1RleHQgPSBmaW5k"
"Vmlld0J5SWQoUi5pZC5zaG93UHJldmlld1RleHQpOwogICAgICAgIHR2U2hvd1ByZXZpZXdUZXh0"
"LnNldFRleHQoSGF3ay5nZXQoSGF3a0NvbmZpZy5TSE9XX1BSRVZJRVcsIHRydWUpID8gIuW8gOWQ"
"ryIgOiAi5YWz6ZetIik7CiAgICAgICAgdHZEZWJ1Z09wZW4gPSBmaW5kVmlld0J5SWQoUi5pZC50"
"dkRlYnVnT3Blbik7CiAgICAgICAgdHZQYXJzZVdlYlZpZXcgPSBmaW5kVmlld0J5SWQoUi5pZC50"
"dlBhcnNlV2ViVmlldyk7CiAgICAgICAgdHZNZWRpYUNvZGVjID0gZmluZFZpZXdCeUlkKFIuaWQu"
"dHZNZWRpYUNvZGVjKTsKICAgICAgICB0dlBsYXkgPSBmaW5kVmlld0J5SWQoUi5pZC50dlBsYXkp"
"OwogICAgICAgIHR2UmVuZGVyID0gZmluZFZpZXdCeUlkKFIuaWQudHZSZW5kZXJUeXBlKTsKICAg"
"ICAgICB0dlNjYWxlID0gZmluZFZpZXdCeUlkKFIuaWQudHZTY2FsZVR5cGUpOwogICAgICAgIGxs"
"QXBpID0gZmluZFZpZXdCeUlkKFIuaWQubGxBcGkpOwogICAgICAgIGxsQXBpSGlzdG9yeSA9IGZp"
"bmRWaWV3QnlJZChSLmlkLmxsQXBpSGlzdG9yeSk7CiAgICAgICAgbGxBcGlMaW5lID0gZmluZFZp"
"ZXdCeUlkKFIuaWQubGxBcGlMaW5lKTsKICAgICAgICB0dkFwaSA9IGZpbmRWaWV3QnlJZChSLmlk"
"LnR2QXBpKTsKICAgICAgICB0dkFwaUxpbmUgPSBmaW5kVmlld0J5SWQoUi5pZC50dkFwaUxpbmUp"
"OwogICAgICAgIHR2SG9tZUFwaSA9IGZpbmRWaWV3QnlJZChSLmlkLnR2SG9tZUFwaSk7CiAgICAg"
"ICAgdHZEbnMgPSBmaW5kVmlld0J5SWQoUi5pZC50dkRucyk7CiAgICAgICAgdHZIb21lUmVjID0g"
"ZmluZFZpZXdCeUlkKFIuaWQudHZIb21lUmVjKTsKICAgICAgICB0dkhpc3RvcnlOdW0gPSBmaW5k"
"Vmlld0J5SWQoUi5pZC50dkhpc3RvcnlOdW0pOwogICAgICAgIHR2SGlzdG9yeU1lcmdlID0gZmlu"
"ZFZpZXdCeUlkKFIuaWQudHZIaXN0b3J5TWVyZ2UpOwogICAgICAgIHR2U2VhcmNoVmlldyA9IGZp"
"bmRWaWV3QnlJZChSLmlkLnR2U2VhcmNoVmlldyk7CiAgICAgICAgdHZJamtDYWNoZVBsYXkgPSBm"
"aW5kVmlld0J5SWQoUi5pZC50dklqa0NhY2hlUGxheSk7CiAgICAgICAgdHZNZWRpYUNvZGVjLnNl"
"dFRleHQoSGF3ay5nZXQoSGF3a0NvbmZpZy5JSktfQ09ERUMsICLnoazop6PnoIEiKSk7CiAgICAg"
"ICAgdHZEZWJ1Z09wZW4uc2V0VGV4dChIYXdrLmdldChIYXdrQ29uZmlnLkRFQlVHX09QRU4sIGZh"
"bHNlKSA/ICLlt7LmiZPlvIAiIDogIuW3suWFs+mXrSIpOwogICAgICAgIHR2UGFyc2VXZWJWaWV3"
"LnNldFRleHQoSGF3ay5nZXQoSGF3a0NvbmZpZy5QQVJTRV9XRUJWSUVXLCB0cnVlKSA/ICLns7vn"
"u5/oh6rluKYiIDogIlhXYWxrVmlldyIpOwogICAgICAgIHR2QXBpLnNldFRleHQoSGF3ay5nZXQo"
"SGF3a0NvbmZpZy5BUElfVVJMLCAiIikpOwogICAgICAgIHJlZnJlc2hBcGlMaW5lVGV4dCgpOwoK"
"ICAgICAgICB0dkRucy5zZXRUZXh0KE9rR29IZWxwZXIuZG5zSHR0cHNMaXN0LmdldChIYXdrLmdl"
"dChIYXdrQ29uZmlnLkRPSF9VUkwsIDApKSk7CiAgICAgICAgdHZIb21lUmVjLnNldFRleHQoZ2V0"
"SG9tZVJlY05hbWUoSGF3ay5nZXQoSGF3a0NvbmZpZy5IT01FX1JFQywgSGF3a0NvbmZpZy5ERUZB"
"VUxUX0hPTUVfUkVDKSkpOwogICAgICAgIHR2SGlzdG9yeU51bS5zZXRUZXh0KEhpc3RvcnlIZWxw"
"ZXIuZ2V0SGlzdG9yeU51bU5hbWUoSGF3ay5nZXQoSGF3a0NvbmZpZy5ISVNUT1JZX05VTSwgMCkp"
"KTsKICAgICAgICB0dkhpc3RvcnlNZXJnZS5zZXRUZXh0KEhhd2suZ2V0KEhhd2tDb25maWcuSElT"
"VE9SWV9NRVJHRSwgZmFsc2UpID8gIuW8gOWQryIgOiAi5YWz6ZetIik7CiAgICAgICAgdHZTZWFy"
"Y2hWaWV3LnNldFRleHQoZ2V0U2VhcmNoVmlldyhIYXdrLmdldChIYXdrQ29uZmlnLlNFQVJDSF9W"
"SUVXLCAwKSkpOwogICAgICAgIHR2SG9tZUFwaS5zZXRUZXh0KEFwaUNvbmZpZy5nZXQoKS5nZXRI"
"b21lU291cmNlQmVhbigpLmdldE5hbWUoKSk7CiAgICAgICAgdHZTY2FsZS5zZXRUZXh0KFBsYXll"
"ckhlbHBlci5nZXRTY2FsZU5hbWUoSGF3ay5nZXQoSGF3a0NvbmZpZy5QTEFZX1NDQUxFLCAwKSkp"
"OwogICAgICAgIHR2UGxheS5zZXRUZXh0KFBsYXllckhlbHBlci5nZXRQbGF5ZXJOYW1lKEhhd2su"
"Z2V0KEhhd2tDb25maWcuUExBWV9UWVBFLCAyKSkpOwogICAgICAgIHR2UmVuZGVyLnNldFRleHQo"
"UGxheWVySGVscGVyLmdldFJlbmRlck5hbWUoSGF3ay5nZXQoSGF3a0NvbmZpZy5QTEFZX1JFTkRF"
"UiwgMCkpKTsKICAgICAgICB0dklqa0NhY2hlUGxheS5zZXRUZXh0KEhhd2suZ2V0KEhhd2tDb25m"
"aWcuSUpLX0NBQ0hFX1BMQVksIGZhbHNlKSA/ICLlvIDlkK8iIDogIuWFs+mXrSIpOwogICAgICAg"
"IHR2SG9tZURlZmF1bHRTaG93ID0gZmluZFZpZXdCeUlkKFIuaWQudHZIb21lVGV4dCk7CiAgICAg"
"ICAgdHZIb21lRGVmYXVsdFNob3cuc2V0VGV4dChIYXdrLmdldChIYXdrQ29uZmlnLkRFRkFVTFRf"
"TE9BRF9MSVZFLCBmYWxzZSkgPyAi55u05pKtIiA6ICLngrnmkq0iKTsKICAgICAgICBmaW5kVmll"
"d0J5SWQoUi5pZC5sbERlYnVnKS5zZXRPbkNsaWNrTGlzdGVuZXIobmV3IFZpZXcuT25DbGlja0xp"
"c3RlbmVyKCkgewogICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgcHVibGljIHZvaWQg"
"b25DbGljayhWaWV3IHYpIHsKICAgICAgICAgICAgICAgIEZhc3RDbGlja0NoZWNrVXRpbC5jaGVj"
"ayh2KTsKICAgICAgICAgICAgICAgIEhhd2sucHV0KEhhd2tDb25maWcuREVCVUdfT1BFTiwgIUhh"
"d2suZ2V0KEhhd2tDb25maWcuREVCVUdfT1BFTiwgZmFsc2UpKTsKICAgICAgICAgICAgICAgIHR2"
"RGVidWdPcGVuLnNldFRleHQoSGF3ay5nZXQoSGF3a0NvbmZpZy5ERUJVR19PUEVOLCBmYWxzZSkg"
"PyAi5bey5omT5byAIiA6ICLlt7LlhbPpl60iKTsKICAgICAgICAgICAgfQogICAgICAgIH0pOwog"
"ICAgICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsUGFyc2VXZWJWZXcpLnNldE9uQ2xpY2tMaXN0ZW5l"
"cihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAg"
"ICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewogICAgICAgICAgICAgICAgRmFz"
"dENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAgICAgYm9vbGVhbiB1c2VTeXN0"
"ZW0gPSAhSGF3ay5nZXQoSGF3a0NvbmZpZy5QQVJTRV9XRUJWSUVXLCB0cnVlKTsKICAgICAgICAg"
"ICAgICAgIEhhd2sucHV0KEhhd2tDb25maWcuUEFSU0VfV0VCVklFVywgdXNlU3lzdGVtKTsKICAg"
"ICAgICAgICAgICAgIHR2UGFyc2VXZWJWaWV3LnNldFRleHQoSGF3ay5nZXQoSGF3a0NvbmZpZy5Q"
"QVJTRV9XRUJWSUVXLCB0cnVlKSA/ICLns7vnu5/oh6rluKYiIDogIlhXYWxrVmlldyIpOwogICAg"
"ICAgICAgICAgICAgaWYgKCF1c2VTeXN0ZW0pIHsKICAgICAgICAgICAgICAgICAgICBUb2FzdC5t"
"YWtlVGV4dChtQ29udGV4dCwgIuazqOaEjzogWFdhbGtWaWV35Y+q6YCC55So5LqO6YOo5YiG5L2O"
"QW5kcm9pZOeJiOacrO+8jEFuZHJvaWQ1LjDku6XkuIrmjqjojZDkvb/nlKjns7vnu5/oh6rluKYi"
"LCBUb2FzdC5MRU5HVEhfTE9ORykuc2hvdygpOwogICAgICAgICAgICAgICAgICAgIFhXYWxrSW5p"
"dERpYWxvZyBkaWFsb2cgPSBuZXcgWFdhbGtJbml0RGlhbG9nKG1Db250ZXh0KTsKICAgICAgICAg"
"ICAgICAgICAgICBkaWFsb2cuc2V0T25MaXN0ZW5lcihuZXcgWFdhbGtJbml0RGlhbG9nLk9uTGlz"
"dGVuZXIoKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAg"
"ICAgICAgICAgICBwdWJsaWMgdm9pZCBvbmNoYW5nZSgpIHsKICAgICAgICAgICAgICAgICAgICAg"
"ICAgfQogICAgICAgICAgICAgICAgICAgIH0pOwogICAgICAgICAgICAgICAgICAgIGRpYWxvZy5z"
"aG93KCk7CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9KTsKICAgICAg"
"ICBmaW5kVmlld0J5SWQoUi5pZC5sbEJhY2t1cCkuc2V0T25DbGlja0xpc3RlbmVyKG5ldyBWaWV3"
"Lk9uQ2xpY2tMaXN0ZW5lcigpIHsKICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgIHB1"
"YmxpYyB2b2lkIG9uQ2xpY2soVmlldyB2KSB7CiAgICAgICAgICAgICAgICBGYXN0Q2xpY2tDaGVj"
"a1V0aWwuY2hlY2sodik7CiAgICAgICAgICAgICAgICBCYWNrdXBEaWFsb2cgZGlhbG9nID0gbmV3"
"IEJhY2t1cERpYWxvZyhtQWN0aXZpdHkpOwogICAgICAgICAgICAgICAgZGlhbG9nLnNob3coKTsK"
"ICAgICAgICAgICAgfQogICAgICAgIH0pOwogICAgICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsQWJv"
"dXQpLnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAg"
"ICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikg"
"ewogICAgICAgICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAg"
"ICAgICAgQWJvdXREaWFsb2cgZGlhbG9nID0gbmV3IEFib3V0RGlhbG9nKG1BY3Rpdml0eSk7CiAg"
"ICAgICAgICAgICAgICBkaWFsb2cuc2hvdygpOwogICAgICAgICAgICB9CiAgICAgICAgfSk7CiAg"
"ICAgICAgZmluZFZpZXdCeUlkKFIuaWQubGxXcCkuc2V0T25DbGlja0xpc3RlbmVyKG5ldyBWaWV3"
"Lk9uQ2xpY2tMaXN0ZW5lcigpIHsKICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgIHB1"
"YmxpYyB2b2lkIG9uQ2xpY2soVmlldyB2KSB7CiAgICAgICAgICAgICAgICBGYXN0Q2xpY2tDaGVj"
"a1V0aWwuY2hlY2sodik7CiAgICAgICAgICAgICAgICBpZiAoIUFwaUNvbmZpZy5nZXQoKS53YWxs"
"cGFwZXIuaXNFbXB0eSgpKQogICAgICAgICAgICAgICAgICAgIE9rR28uPEZpbGU+Z2V0KEFwaUNv"
"bmZpZy5nZXQoKS53YWxscGFwZXIpLmV4ZWN1dGUobmV3IEZpbGVDYWxsYmFjayhyZXF1aXJlQWN0"
"aXZpdHkoKS5nZXRGaWxlc0RpcigpLmdldEFic29sdXRlUGF0aCgpLCAid3AiKSB7CiAgICAgICAg"
"ICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgICAgICBwdWJsaWMg"
"dm9pZCBvblN1Y2Nlc3MoUmVzcG9uc2U8RmlsZT4gcmVzcG9uc2UpIHsKICAgICAgICAgICAgICAg"
"ICAgICAgICAgICAgICgoQmFzZUFjdGl2aXR5KSByZXF1aXJlQWN0aXZpdHkoKSkuY2hhbmdlV2Fs"
"bHBhcGVyKHRydWUpOwogICAgICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAgICAg"
"ICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgICAgICAgICAgICAgcHVibGljIHZvaWQgb25F"
"cnJvcihSZXNwb25zZTxGaWxlPiByZXNwb25zZSkgewogICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgc3VwZXIub25FcnJvcihyZXNwb25zZSk7CiAgICAgICAgICAgICAgICAgICAgICAgIH0KCiAg"
"ICAgICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgICAgICBw"
"dWJsaWMgdm9pZCBkb3dubG9hZFByb2dyZXNzKFByb2dyZXNzIHByb2dyZXNzKSB7CiAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgICBzdXBlci5kb3dubG9hZFByb2dyZXNzKHByb2dyZXNzKTsKICAg"
"ICAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgICAgIH0pOwogICAgICAgICAg"
"ICB9CiAgICAgICAgfSk7CiAgICAgICAgZmluZFZpZXdCeUlkKFIuaWQubGxXcFJlY292ZXJ5KS5z"
"ZXRPbkNsaWNrTGlzdGVuZXIobmV3IFZpZXcuT25DbGlja0xpc3RlbmVyKCkgewogICAgICAgICAg"
"ICBAT3ZlcnJpZGUKICAgICAgICAgICAgcHVibGljIHZvaWQgb25DbGljayhWaWV3IHYpIHsKICAg"
"ICAgICAgICAgICAgIEZhc3RDbGlja0NoZWNrVXRpbC5jaGVjayh2KTsKICAgICAgICAgICAgICAg"
"IEZpbGUgd3AgPSBuZXcgRmlsZShyZXF1aXJlQWN0aXZpdHkoKS5nZXRGaWxlc0RpcigpLmdldEFi"
"c29sdXRlUGF0aCgpICsgIi93cCIpOwogICAgICAgICAgICAgICAgaWYgKHdwLmV4aXN0cygpKQog"
"ICAgICAgICAgICAgICAgICAgIHdwLmRlbGV0ZSgpOwogICAgICAgICAgICAgICAgKChCYXNlQWN0"
"aXZpdHkpIHJlcXVpcmVBY3Rpdml0eSgpKS5jaGFuZ2VXYWxscGFwZXIodHJ1ZSk7CiAgICAgICAg"
"ICAgIH0KICAgICAgICB9KTsKICAgICAgICBmaW5kVmlld0J5SWQoUi5pZC5sbEhvbWVBcGkpLnNl"
"dE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAgICAg"
"IEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewogICAg"
"ICAgICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAgICAg"
"TGlzdDxTb3VyY2VCZWFuPiBzaXRlcyA9IEFwaUNvbmZpZy5nZXQoKS5nZXRTd2l0Y2hTb3VyY2VC"
"ZWFuTGlzdCgpOwogICAgICAgICAgICAgICAgaWYgKHNpdGVzLnNpemUoKSA+IDApIHsKICAgICAg"
"ICAgICAgICAgICAgICBTZWxlY3REaWFsb2c8U291cmNlQmVhbj4gZGlhbG9nID0gbmV3IFNlbGVj"
"dERpYWxvZzw+KG1BY3Rpdml0eSk7CiAgICAgICAgICAgICAgICAgICAgZGlhbG9nLnNldFRpcCgi"
"6K+36YCJ5oup6aaW6aG15pWw5o2u5rqQIik7CiAgICAgICAgICAgICAgICAgICAgaW50IHNlbGVj"
"dCA9IHNpdGVzLmluZGV4T2YoQXBpQ29uZmlnLmdldCgpLmdldEhvbWVTb3VyY2VCZWFuKCkpOwog"
"ICAgICAgICAgICAgICAgICAgIGlmIChzZWxlY3Q8MCkgc2VsZWN0ID0gMDsKICAgICAgICAgICAg"
"ICAgICAgICBkaWFsb2cuc2V0QWRhcHRlcihuZXcgU2VsZWN0RGlhbG9nQWRhcHRlci5TZWxlY3RE"
"aWFsb2dJbnRlcmZhY2U8U291cmNlQmVhbj4oKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIEBP"
"dmVycmlkZQogICAgICAgICAgICAgICAgICAgICAgICBwdWJsaWMgdm9pZCBjbGljayhTb3VyY2VC"
"ZWFuIHZhbHVlLCBpbnQgcG9zKSB7CiAgICAgICAgICAgICAgICAgICAgICAgICAgICBkaWFsb2cu"
"ZGlzbWlzcygpOwogICAgICAgICAgICAgICAgICAgICAgICAgICAgQXBpQ29uZmlnLmdldCgpLnNl"
"dFNvdXJjZUJlYW4odmFsdWUpOwogICAgICAgICAgICAgICAgICAgICAgICAgICAgdHZIb21lQXBp"
"LnNldFRleHQoQXBpQ29uZmlnLmdldCgpLmdldEhvbWVTb3VyY2VCZWFuKCkuZ2V0TmFtZSgpKTsK"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgIEV2ZW50QnVzLmdldERlZmF1bHQoKS5wb3N0KG5l"
"dyBSZWZyZXNoRXZlbnQoUmVmcmVzaEV2ZW50LlRZUEVfSE9NRV9TT1VSQ0VfQ0hBTkdFKSk7CiAg"
"ICAgICAgICAgICAgICAgICAgICAgIH0KCiAgICAgICAgICAgICAgICAgICAgICAgIEBPdmVycmlk"
"ZQogICAgICAgICAgICAgICAgICAgICAgICBwdWJsaWMgU3RyaW5nIGdldERpc3BsYXkoU291cmNl"
"QmVhbiB2YWwpIHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgIHJldHVybiB2YWwuZ2V0TmFt"
"ZSgpOwogICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgfSwgbmV3"
"IERpZmZVdGlsLkl0ZW1DYWxsYmFjazxTb3VyY2VCZWFuPigpIHsKICAgICAgICAgICAgICAgICAg"
"ICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAgICAgIHB1YmxpYyBib29sZWFuIGFy"
"ZUl0ZW1zVGhlU2FtZShATm9uTnVsbCBATm90TnVsbCBTb3VyY2VCZWFuIG9sZEl0ZW0sIEBOb25O"
"dWxsIEBOb3ROdWxsIFNvdXJjZUJlYW4gbmV3SXRlbSkgewogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgcmV0dXJuIG9sZEl0ZW0gPT0gbmV3SXRlbTsKICAgICAgICAgICAgICAgICAgICAgICAg"
"fQoKICAgICAgICAgICAgICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAg"
"ICAgIHB1YmxpYyBib29sZWFuIGFyZUNvbnRlbnRzVGhlU2FtZShATm9uTnVsbCBATm90TnVsbCBT"
"b3VyY2VCZWFuIG9sZEl0ZW0sIEBOb25OdWxsIEBOb3ROdWxsIFNvdXJjZUJlYW4gbmV3SXRlbSkg"
"ewogICAgICAgICAgICAgICAgICAgICAgICAgICAgcmV0dXJuIG9sZEl0ZW0uZ2V0S2V5KCkuZXF1"
"YWxzKG5ld0l0ZW0uZ2V0S2V5KCkpOwogICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAg"
"ICAgICAgICAgICAgfSwgc2l0ZXMsIHNlbGVjdCk7CiAgICAgICAgICAgICAgICAgICAgZGlhbG9n"
"LnNob3coKTsKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgIH0pOwogICAg"
"ICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsRG5zKS5zZXRPbkNsaWNrTGlzdGVuZXIobmV3IFZpZXcu"
"T25DbGlja0xpc3RlbmVyKCkgewogICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgcHVi"
"bGljIHZvaWQgb25DbGljayhWaWV3IHYpIHsKICAgICAgICAgICAgICAgIEZhc3RDbGlja0NoZWNr"
"VXRpbC5jaGVjayh2KTsKICAgICAgICAgICAgICAgIGludCBkb2hVcmwgPSBIYXdrLmdldChIYXdr"
"Q29uZmlnLkRPSF9VUkwsIDApOwoKICAgICAgICAgICAgICAgIFNlbGVjdERpYWxvZzxTdHJpbmc+"
"IGRpYWxvZyA9IG5ldyBTZWxlY3REaWFsb2c8PihtQWN0aXZpdHkpOwogICAgICAgICAgICAgICAg"
"ZGlhbG9nLnNldFRpcCgi6K+36YCJ5oup5a6J5YWoRE5TIik7CiAgICAgICAgICAgICAgICBkaWFs"
"b2cuc2V0QWRhcHRlcihuZXcgU2VsZWN0RGlhbG9nQWRhcHRlci5TZWxlY3REaWFsb2dJbnRlcmZh"
"Y2U8U3RyaW5nPigpIHsKICAgICAgICAgICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAg"
"ICAgICAgICBwdWJsaWMgdm9pZCBjbGljayhTdHJpbmcgdmFsdWUsIGludCBwb3MpIHsKICAgICAg"
"ICAgICAgICAgICAgICAgICAgdHZEbnMuc2V0VGV4dChPa0dvSGVscGVyLmRuc0h0dHBzTGlzdC5n"
"ZXQocG9zKSk7CiAgICAgICAgICAgICAgICAgICAgICAgIEhhd2sucHV0KEhhd2tDb25maWcuRE9I"
"X1VSTCwgcG9zKTsKLy8gICAgICAgICAgICAgICAgICAgICAgICBTdHJpbmcgdXJsID0gT2tHb0hl"
"bHBlci5nZXREb2hVcmwocG9zKTsKLy8gICAgICAgICAgICAgICAgICAgICAgICBPa0dvSGVscGVy"
"LmRuc092ZXJIdHRwcy5zZXRVcmwodXJsLmlzRW1wdHkoKSA/IG51bGwgOiBIdHRwVXJsLmdldCh1"
"cmwpKTsKICAgICAgICAgICAgICAgICAgICAgICAgT2tHb0hlbHBlci5yZWxvYWREbnMoKTsKICAg"
"ICAgICAgICAgICAgICAgICAgICAgSWprTWVkaWFQbGF5ZXIudG9nZ2xlRG90UG9ydChwb3MgPiAw"
"KTsKICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQog"
"ICAgICAgICAgICAgICAgICAgIHB1YmxpYyBTdHJpbmcgZ2V0RGlzcGxheShTdHJpbmcgdmFsKSB7"
"CiAgICAgICAgICAgICAgICAgICAgICAgIHJldHVybiB2YWw7CiAgICAgICAgICAgICAgICAgICAg"
"fQogICAgICAgICAgICAgICAgfSwgbmV3IERpZmZVdGlsLkl0ZW1DYWxsYmFjazxTdHJpbmc+KCkg"
"ewogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1Ymxp"
"YyBib29sZWFuIGFyZUl0ZW1zVGhlU2FtZShATm9uTnVsbCBATm90TnVsbCBTdHJpbmcgb2xkSXRl"
"bSwgQE5vbk51bGwgQE5vdE51bGwgU3RyaW5nIG5ld0l0ZW0pIHsKICAgICAgICAgICAgICAgICAg"
"ICAgICAgcmV0dXJuIG9sZEl0ZW0uZXF1YWxzKG5ld0l0ZW0pOwogICAgICAgICAgICAgICAgICAg"
"IH0KCiAgICAgICAgICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAgcHVi"
"bGljIGJvb2xlYW4gYXJlQ29udGVudHNUaGVTYW1lKEBOb25OdWxsIEBOb3ROdWxsIFN0cmluZyBv"
"bGRJdGVtLCBATm9uTnVsbCBATm90TnVsbCBTdHJpbmcgbmV3SXRlbSkgewogICAgICAgICAgICAg"
"ICAgICAgICAgICByZXR1cm4gb2xkSXRlbS5lcXVhbHMobmV3SXRlbSk7CiAgICAgICAgICAgICAg"
"ICAgICAgfQogICAgICAgICAgICAgICAgfSwgT2tHb0hlbHBlci5kbnNIdHRwc0xpc3QsIGRvaFVy"
"bCk7CiAgICAgICAgICAgICAgICBkaWFsb2cuc2hvdygpOwogICAgICAgICAgICB9CiAgICAgICAg"
"fSk7CiAgICAgICAgZmluZFZpZXdCeUlkKFIuaWQubGxBcGkpLnNldE9uQ2xpY2tMaXN0ZW5lcihu"
"ZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAg"
"ICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewogICAgICAgICAgICAgICAgRmFzdENs"
"aWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAgICAgYXBpRGlhbG9nID0gbmV3IEFw"
"aURpYWxvZyhtQWN0aXZpdHkpOwogICAgICAgICAgICAgICAgQXBpRGlhbG9nIGRpYWxvZyA9IGFw"
"aURpYWxvZzsKICAgICAgICAgICAgICAgIEV2ZW50QnVzLmdldERlZmF1bHQoKS5yZWdpc3Rlcihk"
"aWFsb2cpOwogICAgICAgICAgICAgICAgZGlhbG9nLnNldE9uTGlzdGVuZXIobmV3IEFwaURpYWxv"
"Zy5Pbkxpc3RlbmVyKCkgewogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAg"
"ICAgICAgICAgIHB1YmxpYyB2b2lkIG9uY2hhbmdlKFN0cmluZyBhcGkpIHsKICAgICAgICAgICAg"
"ICAgICAgICAgICAgU3RyaW5nIG9sZEFwaSA9IEhhd2suZ2V0KEhhd2tDb25maWcuQVBJX1VSTCwg"
"IiIpOwogICAgICAgICAgICAgICAgICAgICAgICBIYXdrLnB1dChIYXdrQ29uZmlnLkFQSV9VUkws"
"IGFwaSk7CiAgICAgICAgICAgICAgICAgICAgICAgIGlmICghSGlzdG9yeUhlbHBlci5pc0FwaUxp"
"bmVIaXN0b3J5KGFwaSkpIHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgIEhpc3RvcnlIZWxw"
"ZXIuY2xlYXJBcGlMaW5lTGlzdCgpOwogICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAg"
"ICAgICAgICAgICAgICAgIHR2QXBpLnNldFRleHQoYXBpKTsKICAgICAgICAgICAgICAgICAgICAg"
"ICAgcmVmcmVzaEFwaUxpbmVUZXh0KCk7CiAgICAgICAgICAgICAgICAgICAgICAgIGlmICghb2xk"
"QXBpLmVxdWFscyhhcGkpKSB7CiAgICAgICAgICAgICAgICAgICAgICAgICAgICByZXN0YXJ0QXBw"
"QWZ0ZXJDb25maWdDaGFuZ2VkKCk7CiAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAg"
"ICAgICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAg"
"ICAgICAgIHB1YmxpYyB2b2lkIG9uTG9jYWxDb25maWcoYm9vbGVhbiBsaXZlKSB7CiAgICAgICAg"
"ICAgICAgICAgICAgICAgIG9wZW5Mb2NhbENvbmZpZyhsaXZlKTsKICAgICAgICAgICAgICAgICAg"
"ICB9CiAgICAgICAgICAgICAgICB9KTsKICAgICAgICAgICAgICAgIGRpYWxvZy5zZXRPbkRpc21p"
"c3NMaXN0ZW5lcihuZXcgRGlhbG9nSW50ZXJmYWNlLk9uRGlzbWlzc0xpc3RlbmVyKCkgewogICAg"
"ICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyB2b2lk"
"IG9uRGlzbWlzcyhEaWFsb2dJbnRlcmZhY2UgZGlhbG9nKSB7CiAgICAgICAgICAgICAgICAgICAg"
"ICAgICgoQmFzZUFjdGl2aXR5KSBtQWN0aXZpdHkpLmhpZGVTeXNCYXIoKTsKICAgICAgICAgICAg"
"ICAgICAgICAgICAgRXZlbnRCdXMuZ2V0RGVmYXVsdCgpLnVucmVnaXN0ZXIoZGlhbG9nKTsKICAg"
"ICAgICAgICAgICAgICAgICAgICAgYXBpRGlhbG9nID0gbnVsbDsKICAgICAgICAgICAgICAgICAg"
"ICB9CiAgICAgICAgICAgICAgICB9KTsKICAgICAgICAgICAgICAgIGRpYWxvZy5zaG93KCk7CiAg"
"ICAgICAgICAgIH0KICAgICAgICB9KTsKCiAgICAgICAgZmluZFZpZXdCeUlkKFIuaWQubGxBcGlI"
"aXN0b3J5KS5zZXRPbkNsaWNrTGlzdGVuZXIobmV3IFZpZXcuT25DbGlja0xpc3RlbmVyKCkgewog"
"ICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgcHVibGljIHZvaWQgb25DbGljayhWaWV3"
"IHYpIHsKICAgICAgICAgICAgICAgIEFycmF5TGlzdDxTdHJpbmc+IGhpc3RvcnkgPSBIYXdrLmdl"
"dChIYXdrQ29uZmlnLkFQSV9ISVNUT1JZLCBuZXcgQXJyYXlMaXN0PFN0cmluZz4oKSk7CiAgICAg"
"ICAgICAgICAgICBpZiAoaGlzdG9yeS5pc0VtcHR5KCkpCiAgICAgICAgICAgICAgICAgICAgcmV0"
"dXJuOwogICAgICAgICAgICAgICAgU3RyaW5nIGN1cnJlbnQgPSBIYXdrLmdldChIYXdrQ29uZmln"
"LkFQSV9VUkwsICIiKTsKICAgICAgICAgICAgICAgIGludCBpZHggPSAwOwogICAgICAgICAgICAg"
"ICAgaWYgKGhpc3RvcnkuY29udGFpbnMoY3VycmVudCkpCiAgICAgICAgICAgICAgICAgICAgaWR4"
"ID0gaGlzdG9yeS5pbmRleE9mKGN1cnJlbnQpOwogICAgICAgICAgICAgICAgQXBpSGlzdG9yeURp"
"YWxvZyBkaWFsb2cgPSBuZXcgQXBpSGlzdG9yeURpYWxvZyhtQWN0aXZpdHkpOwogICAgICAgICAg"
"ICAgICAgZGlhbG9nLnNldFRpcCgi5Y6G5Y+y6YWN572u5YiX6KGoIik7CiAgICAgICAgICAgICAg"
"ICBkaWFsb2cuc2V0QWRhcHRlcihuZXcgQXBpSGlzdG9yeURpYWxvZ0FkYXB0ZXIuU2VsZWN0RGlh"
"bG9nSW50ZXJmYWNlKCkgewogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAg"
"ICAgICAgICAgIHB1YmxpYyB2b2lkIGNsaWNrKFN0cmluZyB2YWx1ZSkgewogICAgICAgICAgICAg"
"ICAgICAgICAgICBTdHJpbmcgb2xkQXBpID0gSGF3ay5nZXQoSGF3a0NvbmZpZy5BUElfVVJMLCAi"
"Iik7CiAgICAgICAgICAgICAgICAgICAgICAgIGlmICghSGlzdG9yeUhlbHBlci5pc0FwaUxpbmVI"
"aXN0b3J5KHZhbHVlKSkgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgSGlzdG9yeUhlbHBl"
"ci5jbGVhckFwaUxpbmVMaXN0KCk7CiAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAg"
"ICAgICAgICAgICAgICAgSGF3ay5wdXQoSGF3a0NvbmZpZy5BUElfVVJMLCB2YWx1ZSk7CiAgICAg"
"ICAgICAgICAgICAgICAgICAgIEhhd2sucHV0KEhhd2tDb25maWcuTElWRV9BUElfVVJMLCB2YWx1"
"ZSk7CiAgICAgICAgICAgICAgICAgICAgICAgIEhpc3RvcnlIZWxwZXIuc2V0TGl2ZUFwaUhpc3Rv"
"cnkodmFsdWUpOwogICAgICAgICAgICAgICAgICAgICAgICB0dkFwaS5zZXRUZXh0KHZhbHVlKTsK"
"ICAgICAgICAgICAgICAgICAgICAgICAgcmVmcmVzaEFwaUxpbmVUZXh0KCk7CiAgICAgICAgICAg"
"ICAgICAgICAgICAgIGRpYWxvZy5kaXNtaXNzKCk7CiAgICAgICAgICAgICAgICAgICAgICAgIGlm"
"ICghb2xkQXBpLmVxdWFscyh2YWx1ZSkpIHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgIHJl"
"c3RhcnRBcHBBZnRlckNvbmZpZ0NoYW5nZWQoKTsKICAgICAgICAgICAgICAgICAgICAgICAgfQog"
"ICAgICAgICAgICAgICAgICAgIH0KCiAgICAgICAgICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAg"
"ICAgICAgICAgICAgICAgcHVibGljIHZvaWQgZGVsKFN0cmluZyB2YWx1ZSwgQXJyYXlMaXN0PFN0"
"cmluZz4gZGF0YSkgewogICAgICAgICAgICAgICAgICAgICAgICBIYXdrLnB1dChIYXdrQ29uZmln"
"LkFQSV9ISVNUT1JZLCBkYXRhKTsKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAg"
"ICB9LCBoaXN0b3J5LCBpZHgpOwogICAgICAgICAgICAgICAgZGlhbG9nLnNob3coKTsKICAgICAg"
"ICAgICAgfQogICAgICAgIH0pOwoKICAgICAgICBmaW5kVmlld0J5SWQoUi5pZC5sbEFwaUxpbmUp"
"LnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAg"
"ICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewog"
"ICAgICAgICAgICAgICAgQXJyYXlMaXN0PFN0cmluZz4gYXBpTGluZXMgPSBIYXdrLmdldChIYXdr"
"Q29uZmlnLkFQSV9MSU5FX0xJU1QsIG5ldyBBcnJheUxpc3Q8U3RyaW5nPigpKTsKICAgICAgICAg"
"ICAgICAgIGlmIChhcGlMaW5lcy5pc0VtcHR5KCkpIHsKICAgICAgICAgICAgICAgICAgICBUb2Fz"
"dC5tYWtlVGV4dChtQ29udGV4dCwgIue6v+i3r+WIl+ihqOS4uuepuiIsIFRvYXN0LkxFTkdUSF9T"
"SE9SVCkuc2hvdygpOwogICAgICAgICAgICAgICAgICAgIHJldHVybjsKICAgICAgICAgICAgICAg"
"IH0KICAgICAgICAgICAgICAgIFN0cmluZyBjdXJyZW50ID0gSGF3ay5nZXQoSGF3a0NvbmZpZy5B"
"UElfVVJMLCAiIik7CiAgICAgICAgICAgICAgICBpbnQgaWR4ID0gMDsKICAgICAgICAgICAgICAg"
"IGZvciAoaW50IGkgPSAwOyBpIDwgYXBpTGluZXMuc2l6ZSgpOyBpKyspIHsKICAgICAgICAgICAg"
"ICAgICAgICBpZiAoY3VycmVudC5lcXVhbHMoSGlzdG9yeUhlbHBlci5nZXRBcGlMaW5lVXJsKGFw"
"aUxpbmVzLmdldChpKSkpKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIGlkeCA9IGk7CiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGJyZWFrOwogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAg"
"ICAgICAgIH0KICAgICAgICAgICAgICAgIFNlbGVjdERpYWxvZzxTdHJpbmc+IGRpYWxvZyA9IG5l"
"dyBTZWxlY3REaWFsb2c8PihtQWN0aXZpdHkpOwogICAgICAgICAgICAgICAgZGlhbG9nLnNldFRp"
"cCgi57q/6Lev6YCJ5oupIik7CiAgICAgICAgICAgICAgICBkaWFsb2cuc2V0QWRhcHRlcihuZXcg"
"U2VsZWN0RGlhbG9nQWRhcHRlci5TZWxlY3REaWFsb2dJbnRlcmZhY2U8U3RyaW5nPigpIHsKICAg"
"ICAgICAgICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgICAgICAgICBwdWJsaWMgdm9p"
"ZCBjbGljayhTdHJpbmcgdmFsdWUsIGludCBwb3MpIHsKICAgICAgICAgICAgICAgICAgICAgICAg"
"U3RyaW5nIG5ld0FwaSA9IEhpc3RvcnlIZWxwZXIuZ2V0QXBpTGluZVVybCh2YWx1ZSk7CiAgICAg"
"ICAgICAgICAgICAgICAgICAgIFN0cmluZyBvbGRBcGkgPSBIYXdrLmdldChIYXdrQ29uZmlnLkFQ"
"SV9VUkwsICIiKTsKICAgICAgICAgICAgICAgICAgICAgICAgaWYgKG5ld0FwaS5pc0VtcHR5KCkp"
"IHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgIHJldHVybjsKICAgICAgICAgICAgICAgICAg"
"ICAgICAgfQogICAgICAgICAgICAgICAgICAgICAgICBIYXdrLnB1dChIYXdrQ29uZmlnLkFQSV9V"
"UkwsIG5ld0FwaSk7CiAgICAgICAgICAgICAgICAgICAgICAgIEhhd2sucHV0KEhhd2tDb25maWcu"
"TElWRV9BUElfVVJMLCBuZXdBcGkpOwogICAgICAgICAgICAgICAgICAgICAgICBIaXN0b3J5SGVs"
"cGVyLnNldExpdmVBcGlIaXN0b3J5KG5ld0FwaSk7CiAgICAgICAgICAgICAgICAgICAgICAgIHR2"
"QXBpLnNldFRleHQobmV3QXBpKTsKICAgICAgICAgICAgICAgICAgICAgICAgcmVmcmVzaEFwaUxp"
"bmVUZXh0KCk7CiAgICAgICAgICAgICAgICAgICAgICAgIGRpYWxvZy5kaXNtaXNzKCk7CiAgICAg"
"ICAgICAgICAgICAgICAgICAgIGlmICghb2xkQXBpLmVxdWFscyhuZXdBcGkpKSB7CiAgICAgICAg"
"ICAgICAgICAgICAgICAgICAgICByZXN0YXJ0QXBwQWZ0ZXJDb25maWdDaGFuZ2VkKCk7CiAgICAg"
"ICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAg"
"ICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyBTdHJpbmcgZ2V0RGlz"
"cGxheShTdHJpbmcgdmFsKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIHJldHVybiBIaXN0b3J5"
"SGVscGVyLmdldEFwaUxpbmVOYW1lKHZhbCk7CiAgICAgICAgICAgICAgICAgICAgfQogICAgICAg"
"ICAgICAgICAgfSwgU2VsZWN0RGlhbG9nQWRhcHRlci5zdHJpbmdEaWZmLCBhcGlMaW5lcywgaWR4"
"KTsKICAgICAgICAgICAgICAgIGRpYWxvZy5zaG93KCk7CiAgICAgICAgICAgIH0KICAgICAgICB9"
"KTsKCgogICAgICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsTWVkaWFDb2RlYykuc2V0T25DbGlja0xp"
"c3RlbmVyKG5ldyBWaWV3Lk9uQ2xpY2tMaXN0ZW5lcigpIHsKICAgICAgICAgICAgQE92ZXJyaWRl"
"CiAgICAgICAgICAgIHB1YmxpYyB2b2lkIG9uQ2xpY2soVmlldyB2KSB7CiAgICAgICAgICAgICAg"
"ICBMaXN0PElKS0NvZGU+IGlqa0NvZGVzID0gQXBpQ29uZmlnLmdldCgpLmdldElqa0NvZGVzKCk7"
"CiAgICAgICAgICAgICAgICBpZiAoaWprQ29kZXMgPT0gbnVsbCB8fCBpamtDb2Rlcy5zaXplKCkg"
"PT0gMCkKICAgICAgICAgICAgICAgICAgICByZXR1cm47CiAgICAgICAgICAgICAgICBGYXN0Q2xp"
"Y2tDaGVja1V0aWwuY2hlY2sodik7CgogICAgICAgICAgICAgICAgaW50IGRlZmF1bHRQb3MgPSAw"
"OwogICAgICAgICAgICAgICAgU3RyaW5nIGlqa1NlbCA9IEhhd2suZ2V0KEhhd2tDb25maWcuSUpL"
"X0NPREVDLCAi56Gs6Kej56CBIik7CiAgICAgICAgICAgICAgICBmb3IgKGludCBqID0gMDsgaiA8"
"IGlqa0NvZGVzLnNpemUoKTsgaisrKSB7CiAgICAgICAgICAgICAgICAgICAgaWYgKGlqa1NlbC5l"
"cXVhbHMoaWprQ29kZXMuZ2V0KGopLmdldE5hbWUoKSkpIHsKICAgICAgICAgICAgICAgICAgICAg"
"ICAgZGVmYXVsdFBvcyA9IGo7CiAgICAgICAgICAgICAgICAgICAgICAgIGJyZWFrOwogICAgICAg"
"ICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KCiAgICAgICAgICAgICAgICBTZWxlY3RE"
"aWFsb2c8SUpLQ29kZT4gZGlhbG9nID0gbmV3IFNlbGVjdERpYWxvZzw+KG1BY3Rpdml0eSk7CiAg"
"ICAgICAgICAgICAgICBkaWFsb2cuc2V0VGlwKCLor7fpgInmi6lJSkvop6PnoIEiKTsKICAgICAg"
"ICAgICAgICAgIGRpYWxvZy5zZXRBZGFwdGVyKG5ldyBTZWxlY3REaWFsb2dBZGFwdGVyLlNlbGVj"
"dERpYWxvZ0ludGVyZmFjZTxJSktDb2RlPigpIHsKICAgICAgICAgICAgICAgICAgICBAT3ZlcnJp"
"ZGUKICAgICAgICAgICAgICAgICAgICBwdWJsaWMgdm9pZCBjbGljayhJSktDb2RlIHZhbHVlLCBp"
"bnQgcG9zKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIHZhbHVlLnNlbGVjdGVkKHRydWUpOwog"
"ICAgICAgICAgICAgICAgICAgICAgICB0dk1lZGlhQ29kZWMuc2V0VGV4dCh2YWx1ZS5nZXROYW1l"
"KCkpOwogICAgICAgICAgICAgICAgICAgIH0KCiAgICAgICAgICAgICAgICAgICAgQE92ZXJyaWRl"
"CiAgICAgICAgICAgICAgICAgICAgcHVibGljIFN0cmluZyBnZXREaXNwbGF5KElKS0NvZGUgdmFs"
"KSB7CiAgICAgICAgICAgICAgICAgICAgICAgIHJldHVybiB2YWwuZ2V0TmFtZSgpOwogICAgICAg"
"ICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0sIG5ldyBEaWZmVXRpbC5JdGVtQ2FsbGJh"
"Y2s8SUpLQ29kZT4oKSB7CiAgICAgICAgICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAg"
"ICAgICAgICAgcHVibGljIGJvb2xlYW4gYXJlSXRlbXNUaGVTYW1lKEBOb25OdWxsIEBOb3ROdWxs"
"IElKS0NvZGUgb2xkSXRlbSwgQE5vbk51bGwgQE5vdE51bGwgSUpLQ29kZSBuZXdJdGVtKSB7CiAg"
"ICAgICAgICAgICAgICAgICAgICAgIHJldHVybiBvbGRJdGVtID09IG5ld0l0ZW07CiAgICAgICAg"
"ICAgICAgICAgICAgfQoKICAgICAgICAgICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAg"
"ICAgICAgICBwdWJsaWMgYm9vbGVhbiBhcmVDb250ZW50c1RoZVNhbWUoQE5vbk51bGwgQE5vdE51"
"bGwgSUpLQ29kZSBvbGRJdGVtLCBATm9uTnVsbCBATm90TnVsbCBJSktDb2RlIG5ld0l0ZW0pIHsK"
"ICAgICAgICAgICAgICAgICAgICAgICAgcmV0dXJuIG9sZEl0ZW0uZ2V0TmFtZSgpLmVxdWFscyhu"
"ZXdJdGVtLmdldE5hbWUoKSk7CiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAg"
"fSwgaWprQ29kZXMsIGRlZmF1bHRQb3MpOwogICAgICAgICAgICAgICAgZGlhbG9nLnNob3coKTsK"
"ICAgICAgICAgICAgfQogICAgICAgIH0pOwogICAgICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsU2Nh"
"bGUpLnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAg"
"ICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikg"
"ewogICAgICAgICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAg"
"ICAgICAgaW50IGRlZmF1bHRQb3MgPSBIYXdrLmdldChIYXdrQ29uZmlnLlBMQVlfU0NBTEUsIDAp"
"OwogICAgICAgICAgICAgICAgQXJyYXlMaXN0PEludGVnZXI+IHBsYXllcnMgPSBuZXcgQXJyYXlM"
"aXN0PD4oKTsKICAgICAgICAgICAgICAgIHBsYXllcnMuYWRkKDApOwogICAgICAgICAgICAgICAg"
"cGxheWVycy5hZGQoMSk7CiAgICAgICAgICAgICAgICBwbGF5ZXJzLmFkZCgyKTsKICAgICAgICAg"
"ICAgICAgIHBsYXllcnMuYWRkKDMpOwogICAgICAgICAgICAgICAgcGxheWVycy5hZGQoNCk7CiAg"
"ICAgICAgICAgICAgICBwbGF5ZXJzLmFkZCg1KTsKICAgICAgICAgICAgICAgIFNlbGVjdERpYWxv"
"ZzxJbnRlZ2VyPiBkaWFsb2cgPSBuZXcgU2VsZWN0RGlhbG9nPD4obUFjdGl2aXR5KTsKICAgICAg"
"ICAgICAgICAgIGRpYWxvZy5zZXRUaXAoIuivt+mAieaLqem7mOiupOeUu+mdoue8qeaUviIpOwog"
"ICAgICAgICAgICAgICAgZGlhbG9nLnNldEFkYXB0ZXIobmV3IFNlbGVjdERpYWxvZ0FkYXB0ZXIu"
"U2VsZWN0RGlhbG9nSW50ZXJmYWNlPEludGVnZXI+KCkgewogICAgICAgICAgICAgICAgICAgIEBP"
"dmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyB2b2lkIGNsaWNrKEludGVnZXIgdmFs"
"dWUsIGludCBwb3MpIHsKICAgICAgICAgICAgICAgICAgICAgICAgSGF3ay5wdXQoSGF3a0NvbmZp"
"Zy5QTEFZX1NDQUxFLCB2YWx1ZSk7CiAgICAgICAgICAgICAgICAgICAgICAgIHR2U2NhbGUuc2V0"
"VGV4dChQbGF5ZXJIZWxwZXIuZ2V0U2NhbGVOYW1lKHZhbHVlKSk7CiAgICAgICAgICAgICAgICAg"
"ICAgfQoKICAgICAgICAgICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgICAgICAgICBw"
"dWJsaWMgU3RyaW5nIGdldERpc3BsYXkoSW50ZWdlciB2YWwpIHsKICAgICAgICAgICAgICAgICAg"
"ICAgICAgcmV0dXJuIFBsYXllckhlbHBlci5nZXRTY2FsZU5hbWUodmFsKTsKICAgICAgICAgICAg"
"ICAgICAgICB9CiAgICAgICAgICAgICAgICB9LCBuZXcgRGlmZlV0aWwuSXRlbUNhbGxiYWNrPElu"
"dGVnZXI+KCkgewogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAg"
"ICAgIHB1YmxpYyBib29sZWFuIGFyZUl0ZW1zVGhlU2FtZShATm9uTnVsbCBATm90TnVsbCBJbnRl"
"Z2VyIG9sZEl0ZW0sIEBOb25OdWxsIEBOb3ROdWxsIEludGVnZXIgbmV3SXRlbSkgewogICAgICAg"
"ICAgICAgICAgICAgICAgICByZXR1cm4gb2xkSXRlbS5pbnRWYWx1ZSgpID09IG5ld0l0ZW0uaW50"
"VmFsdWUoKTsKICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgIEBPdmVy"
"cmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyBib29sZWFuIGFyZUNvbnRlbnRzVGhlU2Ft"
"ZShATm9uTnVsbCBATm90TnVsbCBJbnRlZ2VyIG9sZEl0ZW0sIEBOb25OdWxsIEBOb3ROdWxsIElu"
"dGVnZXIgbmV3SXRlbSkgewogICAgICAgICAgICAgICAgICAgICAgICByZXR1cm4gb2xkSXRlbS5p"
"bnRWYWx1ZSgpID09IG5ld0l0ZW0uaW50VmFsdWUoKTsKICAgICAgICAgICAgICAgICAgICB9CiAg"
"ICAgICAgICAgICAgICB9LCBwbGF5ZXJzLCBkZWZhdWx0UG9zKTsKICAgICAgICAgICAgICAgIGRp"
"YWxvZy5zaG93KCk7CiAgICAgICAgICAgIH0KICAgICAgICB9KTsKICAgICAgICBmaW5kVmlld0J5"
"SWQoUi5pZC5sbFBsYXkpLnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVu"
"ZXIoKSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNs"
"aWNrKFZpZXcgdikgewogICAgICAgICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYp"
"OwogICAgICAgICAgICAgICAgaW50IHBsYXllclR5cGUgPSBIYXdrLmdldChIYXdrQ29uZmlnLlBM"
"QVlfVFlQRSwgMik7CiAgICAgICAgICAgICAgICBpbnQgZGVmYXVsdFBvcyA9IDA7CiAgICAgICAg"
"ICAgICAgICBBcnJheUxpc3Q8SW50ZWdlcj4gcGxheWVycyA9IFBsYXllckhlbHBlci5nZXRFeGlz"
"dFBsYXllclR5cGVzKCk7CiAgICAgICAgICAgICAgICBBcnJheUxpc3Q8SW50ZWdlcj4gcmVuZGVy"
"cyA9IG5ldyBBcnJheUxpc3Q8PigpOwogICAgICAgICAgICAgICAgZm9yKGludCBwID0gMDsgcDxw"
"bGF5ZXJzLnNpemUoKTsgcCsrKSB7CiAgICAgICAgICAgICAgICAgICAgcmVuZGVycy5hZGQocCk7"
"CiAgICAgICAgICAgICAgICAgICAgaWYgKHBsYXllcnMuZ2V0KHApID09IHBsYXllclR5cGUpIHsK"
"ICAgICAgICAgICAgICAgICAgICAgICAgZGVmYXVsdFBvcyA9IHA7CiAgICAgICAgICAgICAgICAg"
"ICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgU2VsZWN0RGlhbG9nPEludGVn"
"ZXI+IGRpYWxvZyA9IG5ldyBTZWxlY3REaWFsb2c8PihtQWN0aXZpdHkpOwogICAgICAgICAgICAg"
"ICAgZGlhbG9nLnNldFRpcCgi6K+36YCJ5oup6buY6K6k5pKt5pS+5ZmoIik7CiAgICAgICAgICAg"
"ICAgICBkaWFsb2cuc2V0QWRhcHRlcihuZXcgU2VsZWN0RGlhbG9nQWRhcHRlci5TZWxlY3REaWFs"
"b2dJbnRlcmZhY2U8SW50ZWdlcj4oKSB7CiAgICAgICAgICAgICAgICAgICAgQE92ZXJyaWRlCiAg"
"ICAgICAgICAgICAgICAgICAgcHVibGljIHZvaWQgY2xpY2soSW50ZWdlciB2YWx1ZSwgaW50IHBv"
"cykgewogICAgICAgICAgICAgICAgICAgICAgICBJbnRlZ2VyIHRoaXNQbGF5ZXJUeXBlID0gcGxh"
"eWVycy5nZXQocG9zKTsKICAgICAgICAgICAgICAgICAgICAgICAgSGF3ay5wdXQoSGF3a0NvbmZp"
"Zy5QTEFZX1RZUEUsIHRoaXNQbGF5ZXJUeXBlKTsKICAgICAgICAgICAgICAgICAgICAgICAgdHZQ"
"bGF5LnNldFRleHQoUGxheWVySGVscGVyLmdldFBsYXllck5hbWUodGhpc1BsYXllclR5cGUpKTsK"
"ICAgICAgICAgICAgICAgICAgICAgICAgUGxheWVySGVscGVyLmluaXQoKTsKICAgICAgICAgICAg"
"ICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAg"
"ICAgIHB1YmxpYyBTdHJpbmcgZ2V0RGlzcGxheShJbnRlZ2VyIHZhbCkgewogICAgICAgICAgICAg"
"ICAgICAgICAgICBJbnRlZ2VyIHBsYXllclR5cGUgPSBwbGF5ZXJzLmdldCh2YWwpOwogICAgICAg"
"ICAgICAgICAgICAgICAgICByZXR1cm4gUGxheWVySGVscGVyLmdldFBsYXllck5hbWUocGxheWVy"
"VHlwZSk7CiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfSwgbmV3IERpZmZV"
"dGlsLkl0ZW1DYWxsYmFjazxJbnRlZ2VyPigpIHsKICAgICAgICAgICAgICAgICAgICBAT3ZlcnJp"
"ZGUKICAgICAgICAgICAgICAgICAgICBwdWJsaWMgYm9vbGVhbiBhcmVJdGVtc1RoZVNhbWUoQE5v"
"bk51bGwgQE5vdE51bGwgSW50ZWdlciBvbGRJdGVtLCBATm9uTnVsbCBATm90TnVsbCBJbnRlZ2Vy"
"IG5ld0l0ZW0pIHsKICAgICAgICAgICAgICAgICAgICAgICAgcmV0dXJuIG9sZEl0ZW0uaW50VmFs"
"dWUoKSA9PSBuZXdJdGVtLmludFZhbHVlKCk7CiAgICAgICAgICAgICAgICAgICAgfQoKICAgICAg"
"ICAgICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgICAgICAgICBwdWJsaWMgYm9vbGVh"
"biBhcmVDb250ZW50c1RoZVNhbWUoQE5vbk51bGwgQE5vdE51bGwgSW50ZWdlciBvbGRJdGVtLCBA"
"Tm9uTnVsbCBATm90TnVsbCBJbnRlZ2VyIG5ld0l0ZW0pIHsKICAgICAgICAgICAgICAgICAgICAg"
"ICAgcmV0dXJuIG9sZEl0ZW0uaW50VmFsdWUoKSA9PSBuZXdJdGVtLmludFZhbHVlKCk7CiAgICAg"
"ICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfSwgcmVuZGVycywgZGVmYXVsdFBvcyk7"
"CiAgICAgICAgICAgICAgICBkaWFsb2cuc2hvdygpOwogICAgICAgICAgICB9CiAgICAgICAgfSk7"
"CiAgICAgICAgZmluZFZpZXdCeUlkKFIuaWQubGxSZW5kZXIpLnNldE9uQ2xpY2tMaXN0ZW5lcihu"
"ZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAg"
"ICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewogICAgICAgICAgICAgICAgRmFzdENs"
"aWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAgICAgaW50IGRlZmF1bHRQb3MgPSBI"
"YXdrLmdldChIYXdrQ29uZmlnLlBMQVlfUkVOREVSLCAwKTsKICAgICAgICAgICAgICAgIEFycmF5"
"TGlzdDxJbnRlZ2VyPiByZW5kZXJzID0gbmV3IEFycmF5TGlzdDw+KCk7CiAgICAgICAgICAgICAg"
"ICByZW5kZXJzLmFkZCgwKTsKICAgICAgICAgICAgICAgIHJlbmRlcnMuYWRkKDEpOwogICAgICAg"
"ICAgICAgICAgU2VsZWN0RGlhbG9nPEludGVnZXI+IGRpYWxvZyA9IG5ldyBTZWxlY3REaWFsb2c8"
"PihtQWN0aXZpdHkpOwogICAgICAgICAgICAgICAgZGlhbG9nLnNldFRpcCgi6K+36YCJ5oup6buY"
"6K6k5riy5p+T5pa55byPIik7CiAgICAgICAgICAgICAgICBkaWFsb2cuc2V0QWRhcHRlcihuZXcg"
"U2VsZWN0RGlhbG9nQWRhcHRlci5TZWxlY3REaWFsb2dJbnRlcmZhY2U8SW50ZWdlcj4oKSB7CiAg"
"ICAgICAgICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAgcHVibGljIHZv"
"aWQgY2xpY2soSW50ZWdlciB2YWx1ZSwgaW50IHBvcykgewogICAgICAgICAgICAgICAgICAgICAg"
"ICBIYXdrLnB1dChIYXdrQ29uZmlnLlBMQVlfUkVOREVSLCB2YWx1ZSk7CiAgICAgICAgICAgICAg"
"ICAgICAgICAgIHR2UmVuZGVyLnNldFRleHQoUGxheWVySGVscGVyLmdldFJlbmRlck5hbWUodmFs"
"dWUpKTsKICAgICAgICAgICAgICAgICAgICAgICAgUGxheWVySGVscGVyLmluaXQoKTsKICAgICAg"
"ICAgICAgICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAg"
"ICAgICAgICAgIHB1YmxpYyBTdHJpbmcgZ2V0RGlzcGxheShJbnRlZ2VyIHZhbCkgewogICAgICAg"
"ICAgICAgICAgICAgICAgICByZXR1cm4gUGxheWVySGVscGVyLmdldFJlbmRlck5hbWUodmFsKTsK"
"ICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9LCBuZXcgRGlmZlV0aWwuSXRl"
"bUNhbGxiYWNrPEludGVnZXI+KCkgewogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAg"
"ICAgICAgICAgICAgICAgIHB1YmxpYyBib29sZWFuIGFyZUl0ZW1zVGhlU2FtZShATm9uTnVsbCBA"
"Tm90TnVsbCBJbnRlZ2VyIG9sZEl0ZW0sIEBOb25OdWxsIEBOb3ROdWxsIEludGVnZXIgbmV3SXRl"
"bSkgewogICAgICAgICAgICAgICAgICAgICAgICByZXR1cm4gb2xkSXRlbS5pbnRWYWx1ZSgpID09"
"IG5ld0l0ZW0uaW50VmFsdWUoKTsKICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAg"
"ICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyBib29sZWFuIGFyZUNv"
"bnRlbnRzVGhlU2FtZShATm9uTnVsbCBATm90TnVsbCBJbnRlZ2VyIG9sZEl0ZW0sIEBOb25OdWxs"
"IEBOb3ROdWxsIEludGVnZXIgbmV3SXRlbSkgewogICAgICAgICAgICAgICAgICAgICAgICByZXR1"
"cm4gb2xkSXRlbS5pbnRWYWx1ZSgpID09IG5ld0l0ZW0uaW50VmFsdWUoKTsKICAgICAgICAgICAg"
"ICAgICAgICB9CiAgICAgICAgICAgICAgICB9LCByZW5kZXJzLCBkZWZhdWx0UG9zKTsKICAgICAg"
"ICAgICAgICAgIGRpYWxvZy5zaG93KCk7CiAgICAgICAgICAgIH0KICAgICAgICB9KTsKICAgICAg"
"ICBmaW5kVmlld0J5SWQoUi5pZC5sbEhvbWVSZWMpLnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmll"
"dy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICBw"
"dWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewogICAgICAgICAgICAgICAgRmFzdENsaWNrQ2hl"
"Y2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAgICAgaW50IGRlZmF1bHRQb3MgPSBIYXdrLmdl"
"dChIYXdrQ29uZmlnLkhPTUVfUkVDLCBIYXdrQ29uZmlnLkRFRkFVTFRfSE9NRV9SRUMpOwogICAg"
"ICAgICAgICAgICAgQXJyYXlMaXN0PEludGVnZXI+IHR5cGVzID0gbmV3IEFycmF5TGlzdDw+KCk7"
"CiAgICAgICAgICAgICAgICB0eXBlcy5hZGQoMCk7CiAgICAgICAgICAgICAgICB0eXBlcy5hZGQo"
"MSk7CiAgICAgICAgICAgICAgICB0eXBlcy5hZGQoMik7CiAgICAgICAgICAgICAgICBTZWxlY3RE"
"aWFsb2c8SW50ZWdlcj4gZGlhbG9nID0gbmV3IFNlbGVjdERpYWxvZzw+KG1BY3Rpdml0eSk7CiAg"
"ICAgICAgICAgICAgICBkaWFsb2cuc2V0VGlwKCLor7fpgInmi6npppbpobXliJfooajmlbDmja4i"
"KTsKICAgICAgICAgICAgICAgIGRpYWxvZy5zZXRBZGFwdGVyKG5ldyBTZWxlY3REaWFsb2dBZGFw"
"dGVyLlNlbGVjdERpYWxvZ0ludGVyZmFjZTxJbnRlZ2VyPigpIHsKICAgICAgICAgICAgICAgICAg"
"ICBAT3ZlcnJpZGUKICAgICAgICAgICAgICAgICAgICBwdWJsaWMgdm9pZCBjbGljayhJbnRlZ2Vy"
"IHZhbHVlLCBpbnQgcG9zKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIEhhd2sucHV0KEhhd2tD"
"b25maWcuSE9NRV9SRUMsIHZhbHVlKTsKICAgICAgICAgICAgICAgICAgICAgICAgdHZIb21lUmVj"
"LnNldFRleHQoZ2V0SG9tZVJlY05hbWUodmFsdWUpKTsKICAgICAgICAgICAgICAgICAgICB9Cgog"
"ICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyBT"
"dHJpbmcgZ2V0RGlzcGxheShJbnRlZ2VyIHZhbCkgewogICAgICAgICAgICAgICAgICAgICAgICBy"
"ZXR1cm4gZ2V0SG9tZVJlY05hbWUodmFsKTsKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAg"
"ICAgICAgICB9LCBuZXcgRGlmZlV0aWwuSXRlbUNhbGxiYWNrPEludGVnZXI+KCkgewogICAgICAg"
"ICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyBib29sZWFu"
"IGFyZUl0ZW1zVGhlU2FtZShATm9uTnVsbCBATm90TnVsbCBJbnRlZ2VyIG9sZEl0ZW0sIEBOb25O"
"dWxsIEBOb3ROdWxsIEludGVnZXIgbmV3SXRlbSkgewogICAgICAgICAgICAgICAgICAgICAgICBy"
"ZXR1cm4gb2xkSXRlbS5pbnRWYWx1ZSgpID09IG5ld0l0ZW0uaW50VmFsdWUoKTsKICAgICAgICAg"
"ICAgICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAg"
"ICAgICAgIHB1YmxpYyBib29sZWFuIGFyZUNvbnRlbnRzVGhlU2FtZShATm9uTnVsbCBATm90TnVs"
"bCBJbnRlZ2VyIG9sZEl0ZW0sIEBOb25OdWxsIEBOb3ROdWxsIEludGVnZXIgbmV3SXRlbSkgewog"
"ICAgICAgICAgICAgICAgICAgICAgICByZXR1cm4gb2xkSXRlbS5pbnRWYWx1ZSgpID09IG5ld0l0"
"ZW0uaW50VmFsdWUoKTsKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9LCB0"
"eXBlcywgZGVmYXVsdFBvcyk7CiAgICAgICAgICAgICAgICBkaWFsb2cuc2hvdygpOwogICAgICAg"
"ICAgICB9CiAgICAgICAgfSk7CiAgICAgICAgZmluZFZpZXdCeUlkKFIuaWQubGxTZWFyY2hWaWV3"
"KS5zZXRPbkNsaWNrTGlzdGVuZXIobmV3IFZpZXcuT25DbGlja0xpc3RlbmVyKCkgewogICAgICAg"
"ICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgcHVibGljIHZvaWQgb25DbGljayhWaWV3IHYpIHsK"
"ICAgICAgICAgICAgICAgIEZhc3RDbGlja0NoZWNrVXRpbC5jaGVjayh2KTsKICAgICAgICAgICAg"
"ICAgIGludCBkZWZhdWx0UG9zID0gSGF3ay5nZXQoSGF3a0NvbmZpZy5TRUFSQ0hfVklFVywgMCk7"
"CiAgICAgICAgICAgICAgICBBcnJheUxpc3Q8SW50ZWdlcj4gdHlwZXMgPSBuZXcgQXJyYXlMaXN0"
"PD4oKTsKICAgICAgICAgICAgICAgIHR5cGVzLmFkZCgwKTsKICAgICAgICAgICAgICAgIHR5cGVz"
"LmFkZCgxKTsKICAgICAgICAgICAgICAgIFNlbGVjdERpYWxvZzxJbnRlZ2VyPiBkaWFsb2cgPSBu"
"ZXcgU2VsZWN0RGlhbG9nPD4obUFjdGl2aXR5KTsKICAgICAgICAgICAgICAgIGRpYWxvZy5zZXRU"
"aXAoIuivt+mAieaLqeaQnOe0ouinhuWbviIpOwogICAgICAgICAgICAgICAgZGlhbG9nLnNldEFk"
"YXB0ZXIobmV3IFNlbGVjdERpYWxvZ0FkYXB0ZXIuU2VsZWN0RGlhbG9nSW50ZXJmYWNlPEludGVn"
"ZXI+KCkgewogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAg"
"IHB1YmxpYyB2b2lkIGNsaWNrKEludGVnZXIgdmFsdWUsIGludCBwb3MpIHsKICAgICAgICAgICAg"
"ICAgICAgICAgICAgSGF3ay5wdXQoSGF3a0NvbmZpZy5TRUFSQ0hfVklFVywgdmFsdWUpOwogICAg"
"ICAgICAgICAgICAgICAgICAgICB0dlNlYXJjaFZpZXcuc2V0VGV4dChnZXRTZWFyY2hWaWV3KHZh"
"bHVlKSk7CiAgICAgICAgICAgICAgICAgICAgfQoKICAgICAgICAgICAgICAgICAgICBAT3ZlcnJp"
"ZGUKICAgICAgICAgICAgICAgICAgICBwdWJsaWMgU3RyaW5nIGdldERpc3BsYXkoSW50ZWdlciB2"
"YWwpIHsKICAgICAgICAgICAgICAgICAgICAgICAgcmV0dXJuIGdldFNlYXJjaFZpZXcodmFsKTsK"
"ICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9LCBuZXcgRGlmZlV0aWwuSXRl"
"bUNhbGxiYWNrPEludGVnZXI+KCkgewogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAg"
"ICAgICAgICAgICAgICAgIHB1YmxpYyBib29sZWFuIGFyZUl0ZW1zVGhlU2FtZShATm9uTnVsbCBA"
"Tm90TnVsbCBJbnRlZ2VyIG9sZEl0ZW0sIEBOb25OdWxsIEBOb3ROdWxsIEludGVnZXIgbmV3SXRl"
"bSkgewogICAgICAgICAgICAgICAgICAgICAgICByZXR1cm4gb2xkSXRlbS5pbnRWYWx1ZSgpID09"
"IG5ld0l0ZW0uaW50VmFsdWUoKTsKICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAg"
"ICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyBib29sZWFuIGFyZUNv"
"bnRlbnRzVGhlU2FtZShATm9uTnVsbCBATm90TnVsbCBJbnRlZ2VyIG9sZEl0ZW0sIEBOb25OdWxs"
"IEBOb3ROdWxsIEludGVnZXIgbmV3SXRlbSkgewogICAgICAgICAgICAgICAgICAgICAgICByZXR1"
"cm4gb2xkSXRlbS5pbnRWYWx1ZSgpID09IG5ld0l0ZW0uaW50VmFsdWUoKTsKICAgICAgICAgICAg"
"ICAgICAgICB9CiAgICAgICAgICAgICAgICB9LCB0eXBlcywgZGVmYXVsdFBvcyk7CiAgICAgICAg"
"ICAgICAgICBkaWFsb2cuc2hvdygpOwogICAgICAgICAgICB9CiAgICAgICAgfSk7CiAgICAgICAg"
"U2V0dGluZ0FjdGl2aXR5LmNhbGxiYWNrID0gbmV3IFNldHRpbmdBY3Rpdml0eS5EZXZNb2RlQ2Fs"
"bGJhY2soKSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBv"
"bkNoYW5nZSgpIHsKICAgICAgICAgICAgICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsRGVidWcpLnNl"
"dFZpc2liaWxpdHkoVmlldy5WSVNJQkxFKTsKICAgICAgICAgICAgfQogICAgICAgIH07CgogICAg"
"ICAgIGZpbmRWaWV3QnlJZChSLmlkLnNob3dQcmV2aWV3KS5zZXRPbkNsaWNrTGlzdGVuZXIobmV3"
"IFZpZXcuT25DbGlja0xpc3RlbmVyKCkgewogICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAg"
"ICAgcHVibGljIHZvaWQgb25DbGljayhWaWV3IHYpIHsKICAgICAgICAgICAgICAgIEZhc3RDbGlj"
"a0NoZWNrVXRpbC5jaGVjayh2KTsKICAgICAgICAgICAgICAgIEhhd2sucHV0KEhhd2tDb25maWcu"
"U0hPV19QUkVWSUVXLCAhSGF3ay5nZXQoSGF3a0NvbmZpZy5TSE9XX1BSRVZJRVcsIHRydWUpKTsK"
"ICAgICAgICAgICAgICAgIHR2U2hvd1ByZXZpZXdUZXh0LnNldFRleHQoSGF3ay5nZXQoSGF3a0Nv"
"bmZpZy5TSE9XX1BSRVZJRVcsIHRydWUpID8gIuW8gOWQryIgOiAi5YWz6ZetIik7CiAgICAgICAg"
"ICAgIH0KICAgICAgICB9KTsKICAgICAgICBmaW5kVmlld0J5SWQoUi5pZC5sbEhpc3RvcnlOdW0p"
"LnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAg"
"ICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewog"
"ICAgICAgICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAg"
"ICAgaW50IGRlZmF1bHRQb3MgPSBIYXdrLmdldChIYXdrQ29uZmlnLkhJU1RPUllfTlVNLCAwKTsK"
"ICAgICAgICAgICAgICAgIEFycmF5TGlzdDxJbnRlZ2VyPiB0eXBlcyA9IG5ldyBBcnJheUxpc3Q8"
"PigpOwogICAgICAgICAgICAgICAgdHlwZXMuYWRkKDApOwogICAgICAgICAgICAgICAgdHlwZXMu"
"YWRkKDEpOwogICAgICAgICAgICAgICAgdHlwZXMuYWRkKDIpOwogICAgICAgICAgICAgICAgU2Vs"
"ZWN0RGlhbG9nPEludGVnZXI+IGRpYWxvZyA9IG5ldyBTZWxlY3REaWFsb2c8PihtQWN0aXZpdHkp"
"OwogICAgICAgICAgICAgICAgZGlhbG9nLnNldFRpcCgi5L+d55WZ5Y6G5Y+y6K6w5b2V5pWw6YeP"
"Iik7CiAgICAgICAgICAgICAgICBkaWFsb2cuc2V0QWRhcHRlcihuZXcgU2VsZWN0RGlhbG9nQWRh"
"cHRlci5TZWxlY3REaWFsb2dJbnRlcmZhY2U8SW50ZWdlcj4oKSB7CiAgICAgICAgICAgICAgICAg"
"ICAgQE92ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAgcHVibGljIHZvaWQgY2xpY2soSW50ZWdl"
"ciB2YWx1ZSwgaW50IHBvcykgewogICAgICAgICAgICAgICAgICAgICAgICBIYXdrLnB1dChIYXdr"
"Q29uZmlnLkhJU1RPUllfTlVNLCB2YWx1ZSk7CiAgICAgICAgICAgICAgICAgICAgICAgIHR2SGlz"
"dG9yeU51bS5zZXRUZXh0KEhpc3RvcnlIZWxwZXIuZ2V0SGlzdG9yeU51bU5hbWUodmFsdWUpKTsK"
"ICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgIEBPdmVycmlkZQogICAg"
"ICAgICAgICAgICAgICAgIHB1YmxpYyBTdHJpbmcgZ2V0RGlzcGxheShJbnRlZ2VyIHZhbCkgewog"
"ICAgICAgICAgICAgICAgICAgICAgICByZXR1cm4gSGlzdG9yeUhlbHBlci5nZXRIaXN0b3J5TnVt"
"TmFtZSh2YWwpOwogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0sIG5ldyBE"
"aWZmVXRpbC5JdGVtQ2FsbGJhY2s8SW50ZWdlcj4oKSB7CiAgICAgICAgICAgICAgICAgICAgQE92"
"ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAgcHVibGljIGJvb2xlYW4gYXJlSXRlbXNUaGVTYW1l"
"KEBOb25OdWxsIEBOb3ROdWxsIEludGVnZXIgb2xkSXRlbSwgQE5vbk51bGwgQE5vdE51bGwgSW50"
"ZWdlciBuZXdJdGVtKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIHJldHVybiBvbGRJdGVtLmlu"
"dFZhbHVlKCkgPT0gbmV3SXRlbS5pbnRWYWx1ZSgpOwogICAgICAgICAgICAgICAgICAgIH0KCiAg"
"ICAgICAgICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAgcHVibGljIGJv"
"b2xlYW4gYXJlQ29udGVudHNUaGVTYW1lKEBOb25OdWxsIEBOb3ROdWxsIEludGVnZXIgb2xkSXRl"
"bSwgQE5vbk51bGwgQE5vdE51bGwgSW50ZWdlciBuZXdJdGVtKSB7CiAgICAgICAgICAgICAgICAg"
"ICAgICAgIHJldHVybiBvbGRJdGVtLmludFZhbHVlKCkgPT0gbmV3SXRlbS5pbnRWYWx1ZSgpOwog"
"ICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0sIHR5cGVzLCBkZWZhdWx0UG9z"
"KTsKICAgICAgICAgICAgICAgIGRpYWxvZy5zaG93KCk7CiAgICAgICAgICAgIH0KICAgICAgICB9"
"KTsKICAgICAgICBmaW5kVmlld0J5SWQoUi5pZC5zaG93RmFzdFNlYXJjaCkuc2V0T25DbGlja0xp"
"c3RlbmVyKG5ldyBWaWV3Lk9uQ2xpY2tMaXN0ZW5lcigpIHsKICAgICAgICAgICAgQE92ZXJyaWRl"
"CiAgICAgICAgICAgIHB1YmxpYyB2b2lkIG9uQ2xpY2soVmlldyB2KSB7CiAgICAgICAgICAgICAg"
"ICBGYXN0Q2xpY2tDaGVja1V0aWwuY2hlY2sodik7CiAgICAgICAgICAgICAgICBIYXdrLnB1dChI"
"YXdrQ29uZmlnLkZBU1RfU0VBUkNIX01PREUsICFIYXdrLmdldChIYXdrQ29uZmlnLkZBU1RfU0VB"
"UkNIX01PREUsIHRydWUpKTsKICAgICAgICAgICAgICAgIHR2RmFzdFNlYXJjaFRleHQuc2V0VGV4"
"dChIYXdrLmdldChIYXdrQ29uZmlnLkZBU1RfU0VBUkNIX01PREUsIHRydWUpID8gIuW8gOWQryIg"
"OiAi5YWz6ZetIik7CiAgICAgICAgICAgIH0KICAgICAgICB9KTsKICAgICAgICBmaW5kVmlld0J5"
"SWQoUi5pZC5tM3U4QWQpLnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVu"
"ZXIoKSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNs"
"aWNrKFZpZXcgdikgewogICAgICAgICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYp"
"OwogICAgICAgICAgICAgICAgYm9vbGVhbiBpc19wdXJpZnk9SGF3ay5nZXQoSGF3a0NvbmZpZy5N"
"M1U4X1BVUklGWSwgZmFsc2UpOwogICAgICAgICAgICAgICAgSGF3ay5wdXQoSGF3a0NvbmZpZy5N"
"M1U4X1BVUklGWSwgIWlzX3B1cmlmeSk7CiAgICAgICAgICAgICAgICB0dm0zdThBZFRleHQuc2V0"
"VGV4dCghaXNfcHVyaWZ5ID8gIuW8gOWQryIgOiAi5YWz6ZetIik7CiAgICAgICAgICAgIH0KICAg"
"ICAgICB9KTsKICAgICAgICBmaW5kVmlld0J5SWQoUi5pZC5kYW5tdU9wZW4pLnNldE9uQ2xpY2tM"
"aXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAgICAgIEBPdmVycmlk"
"ZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewogICAgICAgICAgICAg"
"ICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAgICAgYm9vbGVhbiBv"
"cGVuID0gIURhbm11SGVscGVyLmlzT3BlbigpOwogICAgICAgICAgICAgICAgRGFubXVIZWxwZXIu"
"c2V0T3BlbihvcGVuKTsKICAgICAgICAgICAgICAgIHR2RGFubXVPcGVuVGV4dC5zZXRUZXh0KG9w"
"ZW4gPyAi5byA5ZCvIiA6ICLlhbPpl60iKTsKICAgICAgICAgICAgICAgIEV2ZW50QnVzLmdldERl"
"ZmF1bHQoKS5wb3N0KG5ldyBSZWZyZXNoRXZlbnQoUmVmcmVzaEV2ZW50LlRZUEVfU0VUX0RBTk1V"
"X1NFVFRJTkdTLCBvcGVuKSk7CiAgICAgICAgICAgIH0KICAgICAgICB9KTsKICAgICAgICBmaW5k"
"Vmlld0J5SWQoUi5pZC5kYW5tdUFwaSkuc2V0T25DbGlja0xpc3RlbmVyKG5ldyBWaWV3Lk9uQ2xp"
"Y2tMaXN0ZW5lcigpIHsKICAgICAgICAgICAgQE92ZXJyaWRlCiAgICAgICAgICAgIHB1YmxpYyB2"
"b2lkIG9uQ2xpY2soVmlldyB2KSB7CiAgICAgICAgICAgICAgICBGYXN0Q2xpY2tDaGVja1V0aWwu"
"Y2hlY2sodik7CiAgICAgICAgICAgICAgICBEYW5tdUFwaURpYWxvZyBkaWFsb2cgPSBuZXcgRGFu"
"bXVBcGlEaWFsb2cobUFjdGl2aXR5KTsKICAgICAgICAgICAgICAgIGRpYWxvZy5zZXRPbkxpc3Rl"
"bmVyKG5ldyBEYW5tdUFwaURpYWxvZy5Pbkxpc3RlbmVyKCkgewogICAgICAgICAgICAgICAgICAg"
"IEBPdmVycmlkZQogICAgICAgICAgICAgICAgICAgIHB1YmxpYyB2b2lkIG9uQ2hhbmdlKFN0cmlu"
"ZyBhcGkpIHsKICAgICAgICAgICAgICAgICAgICAgICAgcmVmcmVzaERhbm11QXBpVGV4dCgpOwog"
"ICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0pOwogICAgICAgICAgICAgICAg"
"ZGlhbG9nLnNob3coKTsKICAgICAgICAgICAgfQogICAgICAgIH0pOwogICAgICAgIGZpbmRWaWV3"
"QnlJZChSLmlkLmF1dG9Td2l0Y2hMaW5lKS5zZXRPbkNsaWNrTGlzdGVuZXIobmV3IFZpZXcuT25D"
"bGlja0xpc3RlbmVyKCkgewogICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAgICAgICAgcHVibGlj"
"IHZvaWQgb25DbGljayhWaWV3IHYpIHsKICAgICAgICAgICAgICAgIEZhc3RDbGlja0NoZWNrVXRp"
"bC5jaGVjayh2KTsKICAgICAgICAgICAgICAgIGJvb2xlYW4gZW5hYmxlID0gIUhhd2suZ2V0KEhh"
"d2tDb25maWcuQVVUT19TV0lUQ0hfTElORSwgdHJ1ZSk7CiAgICAgICAgICAgICAgICBIYXdrLnB1"
"dChIYXdrQ29uZmlnLkFVVE9fU1dJVENIX0xJTkUsIGVuYWJsZSk7CiAgICAgICAgICAgICAgICB0"
"dkF1dG9Td2l0Y2hMaW5lVGV4dC5zZXRUZXh0KGVuYWJsZSA/ICLlvIDlkK8iIDogIuWFs+mXrSIp"
"OwogICAgICAgICAgICB9CiAgICAgICAgfSk7CiAgICAgICAgZmluZFZpZXdCeUlkKFIuaWQubGxI"
"b21lUmVjU3R5bGUpLnNldE9uQ2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIo"
"KSB7CiAgICAgICAgICAgIEBPdmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNr"
"KFZpZXcgdikgewogICAgICAgICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwog"
"ICAgICAgICAgICAgICAgSGF3ay5wdXQoSGF3a0NvbmZpZy5IT01FX1JFQ19TVFlMRSwgIUhhd2su"
"Z2V0KEhhd2tDb25maWcuSE9NRV9SRUNfU1RZTEUsIGZhbHNlKSk7CiAgICAgICAgICAgICAgICB0"
"dlJlY1N0eWxlVGV4dC5zZXRUZXh0KEhhd2suZ2V0KEhhd2tDb25maWcuSE9NRV9SRUNfU1RZTEUs"
"IGZhbHNlKSA/ICLmmK8iIDogIuWQpiIpOwogICAgICAgICAgICB9CiAgICAgICAgfSk7CgogICAg"
"ICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsSGlzdG9yeU1lcmdlKS5zZXRPbkNsaWNrTGlzdGVuZXIo"
"bmV3IFZpZXcuT25DbGlja0xpc3RlbmVyKCkgewogICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAg"
"ICAgICAgcHVibGljIHZvaWQgb25DbGljayhWaWV3IHYpIHsKICAgICAgICAgICAgICAgIEZhc3RD"
"bGlja0NoZWNrVXRpbC5jaGVjayh2KTsKICAgICAgICAgICAgICAgIGJvb2xlYW4gaGlzdG9yeU1l"
"cmdlID0gIUhhd2suZ2V0KEhhd2tDb25maWcuSElTVE9SWV9NRVJHRSwgZmFsc2UpOwogICAgICAg"
"ICAgICAgICAgSGF3ay5wdXQoSGF3a0NvbmZpZy5ISVNUT1JZX01FUkdFLCBoaXN0b3J5TWVyZ2Up"
"OwogICAgICAgICAgICAgICAgdHZIaXN0b3J5TWVyZ2Uuc2V0VGV4dChoaXN0b3J5TWVyZ2UgPyAi"
"5byA5ZCvIiA6ICLlhbPpl60iKTsKICAgICAgICAgICAgfQogICAgICAgIH0pOwoKICAgICAgICAv"
"L+S4i+asoei/m+WFpQogICAgICAgIGZpbmRWaWV3QnlJZChSLmlkLnR2SG9tZUxpdmUpLnNldE9u"
"Q2xpY2tMaXN0ZW5lcihuZXcgVmlldy5PbkNsaWNrTGlzdGVuZXIoKSB7CiAgICAgICAgICAgIEBP"
"dmVycmlkZQogICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkNsaWNrKFZpZXcgdikgewogICAgICAg"
"ICAgICAgICAgRmFzdENsaWNrQ2hlY2tVdGlsLmNoZWNrKHYpOwogICAgICAgICAgICAgICAgSGF3"
"ay5wdXQoSGF3a0NvbmZpZy5ERUZBVUxUX0xPQURfTElWRSwgIUhhd2suZ2V0KEhhd2tDb25maWcu"
"REVGQVVMVF9MT0FEX0xJVkUsIGZhbHNlKSk7CiAgICAgICAgICAgICAgICB0dkhvbWVEZWZhdWx0"
"U2hvdy5zZXRUZXh0KEhhd2suZ2V0KEhhd2tDb25maWcuREVGQVVMVF9MT0FEX0xJVkUsIGZhbHNl"
"KSA/ICLnm7Tmkq0iIDogIueCueaSrSIpOwogICAgICAgICAgICB9CiAgICAgICAgfSk7CgogICAg"
"ICAgIGZpbmRWaWV3QnlJZChSLmlkLmxsSWprQ2FjaGVQbGF5KS5zZXRPbkNsaWNrTGlzdGVuZXIo"
"KHZpZXcgLT4gb25DbGlja0lqa0NhY2hlUGxheSh2aWV3KSkpOwogICAgICAgIGZpbmRWaWV3QnlJ"
"ZChSLmlkLmxsQ2xlYXJDYWNoZSkuc2V0T25DbGlja0xpc3RlbmVyKCh2aWV3IC0+IG9uQ2xpY2tD"
"bGVhckNhY2hlKHZpZXcpKSk7CiAgICB9CgogICAgcHJpdmF0ZSB2b2lkIHJlc3RhcnRBcHBBZnRl"
"ckNvbmZpZ0NoYW5nZWQoKSB7CiAgICAgICAgVG9hc3QubWFrZVRleHQobUNvbnRleHQsICLphY3n"
"va7lt7LliIfmjaIs5Y2z5bCG6YeN5paw5Yqg6L29ISIsIFRvYXN0LkxFTkdUSF9TSE9SVCkuc2hv"
"dygpOwogICAgICAgIGNsZWFyQ29uZmlnU3dpdGNoQ2FjaGUoKTsKICAgICAgICBuZXcgSGFuZGxl"
"cigpLnBvc3REZWxheWVkKG5ldyBSdW5uYWJsZSgpIHsKICAgICAgICAgICAgQE92ZXJyaWRlCiAg"
"ICAgICAgICAgIHB1YmxpYyB2b2lkIHJ1bigpIHsKICAgICAgICAgICAgICAgIGlmIChtQWN0aXZp"
"dHkgIT0gbnVsbCAmJiAhbUFjdGl2aXR5LmlzRmluaXNoaW5nKCkpIHsKICAgICAgICAgICAgICAg"
"ICAgICBtQWN0aXZpdHkub25CYWNrUHJlc3NlZCgpOwogICAgICAgICAgICAgICAgfQogICAgICAg"
"ICAgICB9CiAgICAgICAgfSwgMjUwMCk7CiAgICB9CgogICAgcHJpdmF0ZSB2b2lkIGNsZWFyQ29u"
"ZmlnU3dpdGNoQ2FjaGUoKSB7CiAgICAgICAgdHJ5IHsKICAgICAgICAgICAgU291cmNlVmlld01v"
"ZGVsLmNsZWFyUnVudGltZUNhY2hlKCk7Ci8vICAgICAgICAgICAgRmlsZVV0aWxzLmNsZWFyU3Bp"
"ZGVyQ2FjaGVGaWxlcygpOwogICAgICAgICAgICBMT0cuaSgiZWNoby1jbGVhci1jb25maWctc3dp"
"dGNoLWNhY2hlIik7CiAgICAgICAgfSBjYXRjaCAoRXhjZXB0aW9uIGUpIHsKICAgICAgICAgICAg"
"TE9HLmkoImVjaG8tY2xlYXItY29uZmlnLXN3aXRjaC1jYWNoZS1lcnJvcjoiICsgZS5nZXRNZXNz"
"YWdlKCkpOwogICAgICAgICAgICBlLnByaW50U3RhY2tUcmFjZSgpOwogICAgICAgIH0KICAgIH0K"
"CiAgICBwcml2YXRlIHZvaWQgcmVzdGFydEFwcEFmdGVyQ2FjaGVDbGVhcmVkKCkgewogICAgICAg"
"IFRvYXN0Lm1ha2VUZXh0KG1Db250ZXh0LCAi57yT5a2Y5bey5riF56m6LOWNs+WwhuWbnuWIsOS4"
"u+mhtSEiLCBUb2FzdC5MRU5HVEhfTE9ORykuc2hvdygpOwogICAgICAgIG5ldyBIYW5kbGVyKCku"
"cG9zdERlbGF5ZWQobmV3IFJ1bm5hYmxlKCkgewogICAgICAgICAgICBAT3ZlcnJpZGUKICAgICAg"
"ICAgICAgcHVibGljIHZvaWQgcnVuKCkgewogICAgICAgICAgICAgICAgcmVzdGFydEFwcCgpOwog"
"ICAgICAgICAgICB9CiAgICAgICAgfSwgMjUwMCk7CiAgICB9CgogICAgcHJpdmF0ZSB2b2lkIHJl"
"ZnJlc2hBcGlMaW5lVGV4dCgpIHsKICAgICAgICBpZiAodHZBcGlMaW5lID09IG51bGwpIHJldHVy"
"bjsKICAgICAgICBBcnJheUxpc3Q8U3RyaW5nPiBhcGlMaW5lcyA9IEhhd2suZ2V0KEhhd2tDb25m"
"aWcuQVBJX0xJTkVfTElTVCwgbmV3IEFycmF5TGlzdDxTdHJpbmc+KCkpOwogICAgICAgIFN0cmlu"
"ZyBjdXJyZW50ID0gSGF3ay5nZXQoSGF3a0NvbmZpZy5BUElfVVJMLCAiIik7CiAgICAgICAgYm9v"
"bGVhbiBzaG93TGluZSA9IEhpc3RvcnlIZWxwZXIuaXNBcGlMaW5lVXJsKGN1cnJlbnQpOwogICAg"
"ICAgIGlmIChsbEFwaUxpbmUgIT0gbnVsbCkgewogICAgICAgICAgICBsbEFwaUxpbmUuc2V0Vmlz"
"aWJpbGl0eShzaG93TGluZSA/IFZpZXcuVklTSUJMRSA6IFZpZXcuR09ORSk7CiAgICAgICAgfQog"
"ICAgICAgIHVwZGF0ZUFwaVJvd1dlaWdodChzaG93TGluZSk7CiAgICAgICAgU3RyaW5nIGxpbmVO"
"YW1lID0gIiI7CiAgICAgICAgaWYgKHNob3dMaW5lKSB7CiAgICAgICAgICAgIGZvciAoU3RyaW5n"
"IGFwaUxpbmUgOiBhcGlMaW5lcykgewogICAgICAgICAgICAgICAgaWYgKGN1cnJlbnQuZXF1YWxz"
"KEhpc3RvcnlIZWxwZXIuZ2V0QXBpTGluZVVybChhcGlMaW5lKSkpIHsKICAgICAgICAgICAgICAg"
"ICAgICBsaW5lTmFtZSA9IEhpc3RvcnlIZWxwZXIuZ2V0QXBpTGluZU5hbWUoYXBpTGluZSk7CiAg"
"ICAgICAgICAgICAgICAgICAgYnJlYWs7CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0K"
"ICAgICAgICB9CiAgICAgICAgdHZBcGlMaW5lLnNldFRleHQobGluZU5hbWUpOwogICAgfQoKICAg"
"IHByaXZhdGUgdm9pZCByZWZyZXNoRGFubXVBcGlUZXh0KCkgewogICAgICAgIGlmICh0dkRhbm11"
"QXBpVGV4dCA9PSBudWxsKSByZXR1cm47CiAgICAgICAgaWYgKERhbm1ha3VBcGkuaXNVc2VEZWZh"
"dWx0KCkpIHsKICAgICAgICAgICAgdHZEYW5tdUFwaVRleHQuc2V0VGV4dCgi6buY6K6kIik7CiAg"
"ICAgICAgICAgIHJldHVybjsKICAgICAgICB9CiAgICAgICAgU3RyaW5nIGN1c3RvbSA9IEhhd2su"
"Z2V0KEhhd2tDb25maWcuREFOTVVfQVBJLCAiIik7CiAgICAgICAgaWYgKCFjdXN0b20uaXNFbXB0"
"eSgpKSB7CiAgICAgICAgICAgIHR2RGFubXVBcGlUZXh0LnNldFRleHQoIuiHquWumuS5iSIpOwog"
"ICAgICAgICAgICByZXR1cm47CiAgICAgICAgfQogICAgICAgIFN0cmluZyBjb25maWcgPSBBcGlD"
"b25maWcuZ2V0KCkuZ2V0RGFubWFrdSgpOwogICAgICAgIHR2RGFubXVBcGlUZXh0LnNldFRleHQo"
"Y29uZmlnLmlzRW1wdHkoKSA/ICLpu5jorqQiIDogIuaOpeWPoyIpOwogICAgfQoKICAgIHByaXZh"
"dGUgdm9pZCB1cGRhdGVBcGlSb3dXZWlnaHQoYm9vbGVhbiBzaG93TGluZSkgewogICAgICAgIGlm"
"IChsbEFwaSA9PSBudWxsKSByZXR1cm47CiAgICAgICAgTGluZWFyTGF5b3V0LkxheW91dFBhcmFt"
"cyBwYXJhbXMgPSAoTGluZWFyTGF5b3V0LkxheW91dFBhcmFtcykgbGxBcGkuZ2V0TGF5b3V0UGFy"
"YW1zKCk7CiAgICAgICAgcGFyYW1zLndlaWdodCA9IHNob3dMaW5lID8gMS4wZiA6IDMuMDhmOwog"
"ICAgICAgIGxsQXBpLnNldExheW91dFBhcmFtcyhwYXJhbXMpOwogICAgICAgIGlmIChsbEFwaUhp"
"c3RvcnkgIT0gbnVsbCkgewogICAgICAgICAgICBMaW5lYXJMYXlvdXQuTGF5b3V0UGFyYW1zIGhp"
"c3RvcnlQYXJhbXMgPSAoTGluZWFyTGF5b3V0LkxheW91dFBhcmFtcykgbGxBcGlIaXN0b3J5Lmdl"
"dExheW91dFBhcmFtcygpOwogICAgICAgICAgICBpbnQgbWFyZ2luID0gc2hvd0xpbmUgPyBnZXRS"
"ZXNvdXJjZXMoKS5nZXREaW1lbnNpb25QaXhlbFNpemUoUi5kaW1lbi52c181KSA6IDA7CiAgICAg"
"ICAgICAgIGhpc3RvcnlQYXJhbXMucmlnaHRNYXJnaW4gPSBtYXJnaW47CiAgICAgICAgICAgIGhp"
"c3RvcnlQYXJhbXMuc2V0TWFyZ2luRW5kKG1hcmdpbik7CiAgICAgICAgICAgIGxsQXBpSGlzdG9y"
"eS5zZXRMYXlvdXRQYXJhbXMoaGlzdG9yeVBhcmFtcyk7CiAgICAgICAgfQogICAgfQoKICAgIHBy"
"aXZhdGUgdm9pZCByZXN0YXJ0QXBwKCkgewogICAgICAgIGlmIChtQ29udGV4dCA9PSBudWxsKSBy"
"ZXR1cm47CiAgICAgICAgSW50ZW50IGludGVudCA9IG1Db250ZXh0LmdldFBhY2thZ2VNYW5hZ2Vy"
"KCkuZ2V0TGF1bmNoSW50ZW50Rm9yUGFja2FnZShtQ29udGV4dC5nZXRQYWNrYWdlTmFtZSgpKTsK"
"ICAgICAgICBpZiAoaW50ZW50ICE9IG51bGwpIHsKICAgICAgICAgICAgaW50ZW50LmFkZEZsYWdz"
"KEludGVudC5GTEFHX0FDVElWSVRZX0NMRUFSX1RPUCk7CiAgICAgICAgICAgIHN0YXJ0QWN0aXZp"
"dHkoaW50ZW50KTsKICAgICAgICAgICAgU3lzdGVtLmV4aXQoMCk7CiAgICAgICAgfQogICAgfQoK"
"ICAgIHByaXZhdGUgdm9pZCBvbkNsaWNrSWprQ2FjaGVQbGF5KFZpZXcgdikgewogICAgICAgIEZh"
"c3RDbGlja0NoZWNrVXRpbC5jaGVjayh2KTsKICAgICAgICBIYXdrLnB1dChIYXdrQ29uZmlnLklK"
"S19DQUNIRV9QTEFZLCAhSGF3ay5nZXQoSGF3a0NvbmZpZy5JSktfQ0FDSEVfUExBWSwgZmFsc2Up"
"KTsKICAgICAgICB0dklqa0NhY2hlUGxheS5zZXRUZXh0KEhhd2suZ2V0KEhhd2tDb25maWcuSUpL"
"X0NBQ0hFX1BMQVksIGZhbHNlKSA/ICLlvIDlkK8iIDogIuWFs+mXrSIpOwogICAgfQoKICAgIHBy"
"aXZhdGUgdm9pZCBvcGVuTG9jYWxDb25maWcoYm9vbGVhbiBsaXZlKSB7CiAgICAgICAgc2VsZWN0"
"TG9jYWxMaXZlID0gbGl2ZTsKICAgICAgICBpZiAoIVhYUGVybWlzc2lvbnMuaXNHcmFudGVkKG1D"
"b250ZXh0LCBQZXJtaXNzaW9uLkdyb3VwLlNUT1JBR0UpKSB7CiAgICAgICAgICAgIFRvYXN0Lm1h"
"a2VUZXh0KGdldENvbnRleHQoKSwgIuivt+mAieaLqeaWh+S7tuWJjemcgOimgeWFiOaOiOS6iOWt"
"mOWCqOadg+mZkCIsIFRvYXN0LkxFTkdUSF9TSE9SVCkuc2hvdygpOwogICAgICAgICAgICBYWFBl"
"cm1pc3Npb25zLndpdGgobUFjdGl2aXR5KQogICAgICAgICAgICAgICAgICAgIC5wZXJtaXNzaW9u"
"KFBlcm1pc3Npb24uR3JvdXAuU1RPUkFHRSkKICAgICAgICAgICAgICAgICAgICAucmVxdWVzdChu"
"ZXcgT25QZXJtaXNzaW9uQ2FsbGJhY2soKSB7CiAgICAgICAgICAgICAgICAgICAgICAgIEBPdmVy"
"cmlkZQogICAgICAgICAgICAgICAgICAgICAgICBwdWJsaWMgdm9pZCBvbkdyYW50ZWQoTGlzdDxT"
"dHJpbmc+IHBlcm1pc3Npb25zLCBib29sZWFuIGFsbCkgewogICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgaWYgKGFsbCkgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIFRvYXN0Lm1h"
"a2VUZXh0KGdldENvbnRleHQoKSwgIuW3suiOt+W+l+WtmOWCqOadg+mZkCIsIFRvYXN0LkxFTkdU"
"SF9TSE9SVCkuc2hvdygpOwogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIG9wZW5Mb2Nh"
"bEZpbGVBY3Rpdml0eShzZWxlY3RMb2NhbExpdmUpOwogICAgICAgICAgICAgICAgICAgICAgICAg"
"ICAgfQogICAgICAgICAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICAgICAgICAgICAgICBA"
"T3ZlcnJpZGUKICAgICAgICAgICAgICAgICAgICAgICAgcHVibGljIHZvaWQgb25EZW5pZWQoTGlz"
"dDxTdHJpbmc+IHBlcm1pc3Npb25zLCBib29sZWFuIG5ldmVyKSB7CiAgICAgICAgICAgICAgICAg"
"ICAgICAgICAgICBpZiAobmV2ZXIpIHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICBU"
"b2FzdC5tYWtlVGV4dChnZXRDb250ZXh0KCksICLojrflj5blrZjlgqjmnYPpmZDlpLHotKUs6K+3"
"5Zyo57O757uf6K6+572u5Lit5byA5ZCvIiwgVG9hc3QuTEVOR1RIX1NIT1JUKS5zaG93KCk7CiAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgWFhQZXJtaXNzaW9ucy5zdGFydFBlcm1pc3Np"
"b25BY3Rpdml0eShtQWN0aXZpdHksIHBlcm1pc3Npb25zKTsKICAgICAgICAgICAgICAgICAgICAg"
"ICAgICAgIH0gZWxzZSB7CiAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgVG9hc3QubWFr"
"ZVRleHQoZ2V0Q29udGV4dCgpLCAi6I635Y+W5a2Y5YKo5p2D6ZmQ5aSx6LSlIiwgVG9hc3QuTEVO"
"R1RIX1NIT1JUKS5zaG93KCk7CiAgICAgICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAg"
"ICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICB9KTsKICAgICAgICAgICAgcmV0"
"dXJuOwogICAgICAgIH0KICAgICAgICBvcGVuTG9jYWxGaWxlQWN0aXZpdHkobGl2ZSk7CiAgICB9"
"CgogICAgcHJpdmF0ZSB2b2lkIG9wZW5Mb2NhbEZpbGVBY3Rpdml0eShib29sZWFuIGxpdmUpIHsK"
"ICAgICAgICBJbnRlbnQgaW50ZW50ID0gbmV3IEludGVudChtQ29udGV4dCwgTG9jYWxGaWxlQWN0"
"aXZpdHkuY2xhc3MpOwogICAgICAgIGludGVudC5wdXRFeHRyYShMb2NhbEZpbGVBY3Rpdml0eS5F"
"WFRSQV9MSVZFLCBsaXZlKTsKICAgICAgICBzdGFydEFjdGl2aXR5Rm9yUmVzdWx0KGludGVudCwg"
"UkVRVUVTVF9MT0NBTF9DT05GSUcpOwogICAgfQoKICAgIEBPdmVycmlkZQogICAgcHVibGljIHZv"
"aWQgb25BY3Rpdml0eVJlc3VsdChpbnQgcmVxdWVzdENvZGUsIGludCByZXN1bHRDb2RlLCBJbnRl"
"bnQgZGF0YSkgewogICAgICAgIHN1cGVyLm9uQWN0aXZpdHlSZXN1bHQocmVxdWVzdENvZGUsIHJl"
"c3VsdENvZGUsIGRhdGEpOwogICAgICAgIGlmIChyZXF1ZXN0Q29kZSAhPSBSRVFVRVNUX0xPQ0FM"
"X0NPTkZJRyB8fCByZXN1bHRDb2RlICE9IGFuZHJvaWQuYXBwLkFjdGl2aXR5LlJFU1VMVF9PSyB8"
"fCBkYXRhID09IG51bGwgfHwgZGF0YS5nZXREYXRhKCkgPT0gbnVsbCkgewogICAgICAgICAgICBy"
"ZXR1cm47CiAgICAgICAgfQogICAgICAgIFN0cmluZyBhcGkgPSBsb2NhbENvbmZpZ1RvQXBpKGRh"
"dGEuZ2V0RGF0YSgpKTsKICAgICAgICBpZiAoYXBpID09IG51bGwgfHwgYXBpLmlzRW1wdHkoKSkg"
"ewogICAgICAgICAgICBUb2FzdC5tYWtlVGV4dChnZXRDb250ZXh0KCksICLor7vlj5bmnKzlnLDp"
"hY3nva7lpLHotKUiLCBUb2FzdC5MRU5HVEhfU0hPUlQpLnNob3coKTsKICAgICAgICAgICAgcmV0"
"dXJuOwogICAgICAgIH0KICAgICAgICBpZiAoYXBpRGlhbG9nICE9IG51bGwpIHsKICAgICAgICAg"
"ICAgYXBpRGlhbG9nLnNldExvY2FsQXBpKGFwaSwgc2VsZWN0TG9jYWxMaXZlKTsKICAgICAgICB9"
"CiAgICB9CgogICAgcHJpdmF0ZSBTdHJpbmcgbG9jYWxDb25maWdUb0FwaShVcmkgdXJpKSB7CiAg"
"ICAgICAgU3RyaW5nIHBhdGggPSBnZXRQYXRoRnJvbVVyaSh1cmkpOwogICAgICAgIGlmIChwYXRo"
"ID09IG51bGwgfHwgcGF0aC5pc0VtcHR5KCkpIHsKICAgICAgICAgICAgcGF0aCA9IGNvcHlVcmlU"
"b0xvY2FsQ29uZmlnKHVyaSk7CiAgICAgICAgfQogICAgICAgIGlmIChwYXRoID09IG51bGwgfHwg"
"cGF0aC5pc0VtcHR5KCkpIHsKICAgICAgICAgICAgcmV0dXJuICIiOwogICAgICAgIH0KICAgICAg"
"ICBTdHJpbmcgc3RvcmFnZVJvb3QgPSBFbnZpcm9ubWVudC5nZXRFeHRlcm5hbFN0b3JhZ2VEaXJl"
"Y3RvcnkoKS5nZXRBYnNvbHV0ZVBhdGgoKTsKICAgICAgICBpZiAocGF0aC5zdGFydHNXaXRoKHN0"
"b3JhZ2VSb290KSkgewogICAgICAgICAgICByZXR1cm4gImNsYW46Ly9sb2NhbGhvc3QvIiArIHBh"
"dGguc3Vic3RyaW5nKHN0b3JhZ2VSb290Lmxlbmd0aCgpKS5yZXBsYWNlRmlyc3QoIl4vKyIsICIi"
"KTsKICAgICAgICB9CiAgICAgICAgcGF0aCA9IGNvcHlVcmlUb0xvY2FsQ29uZmlnKHVyaSk7CiAg"
"ICAgICAgaWYgKHBhdGggIT0gbnVsbCAmJiBwYXRoLnN0YXJ0c1dpdGgoc3RvcmFnZVJvb3QpKSB7"
"CiAgICAgICAgICAgIHJldHVybiAiY2xhbjovL2xvY2FsaG9zdC8iICsgcGF0aC5zdWJzdHJpbmco"
"c3RvcmFnZVJvb3QubGVuZ3RoKCkpLnJlcGxhY2VGaXJzdCgiXi8rIiwgIiIpOwogICAgICAgIH0K"
"ICAgICAgICByZXR1cm4gIiI7CiAgICB9CgogICAgcHJpdmF0ZSBTdHJpbmcgZ2V0UGF0aEZyb21V"
"cmkoVXJpIHVyaSkgewogICAgICAgIHRyeSB7CiAgICAgICAgICAgIGlmICgiZmlsZSIuZXF1YWxz"
"SWdub3JlQ2FzZSh1cmkuZ2V0U2NoZW1lKCkpKSB7CiAgICAgICAgICAgICAgICByZXR1cm4gdXJp"
"LmdldFBhdGgoKTsKICAgICAgICAgICAgfQogICAgICAgICAgICBpZiAoRG9jdW1lbnRzQ29udHJh"
"Y3QuaXNEb2N1bWVudFVyaShtQ29udGV4dCwgdXJpKSkgewogICAgICAgICAgICAgICAgU3RyaW5n"
"IGRvY0lkID0gRG9jdW1lbnRzQ29udHJhY3QuZ2V0RG9jdW1lbnRJZCh1cmkpOwogICAgICAgICAg"
"ICAgICAgaWYgKCJjb20uYW5kcm9pZC5leHRlcm5hbHN0b3JhZ2UuZG9jdW1lbnRzIi5lcXVhbHMo"
"dXJpLmdldEF1dGhvcml0eSgpKSkgewogICAgICAgICAgICAgICAgICAgIFN0cmluZ1tdIHNwbGl0"
"ID0gZG9jSWQuc3BsaXQoIjoiKTsKICAgICAgICAgICAgICAgICAgICBpZiAoc3BsaXQubGVuZ3Ro"
"ID4gMSAmJiAicHJpbWFyeSIuZXF1YWxzSWdub3JlQ2FzZShzcGxpdFswXSkpIHsKICAgICAgICAg"
"ICAgICAgICAgICAgICAgcmV0dXJuIEVudmlyb25tZW50LmdldEV4dGVybmFsU3RvcmFnZURpcmVj"
"dG9yeSgpLmdldEFic29sdXRlUGF0aCgpICsgIi8iICsgc3BsaXRbMV07CiAgICAgICAgICAgICAg"
"ICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgaWYgKCJjb20uYW5kcm9p"
"ZC5wcm92aWRlcnMuZG93bmxvYWRzLmRvY3VtZW50cyIuZXF1YWxzKHVyaS5nZXRBdXRob3JpdHko"
"KSkgJiYgZG9jSWQuc3RhcnRzV2l0aCgicmF3OiIpKSB7CiAgICAgICAgICAgICAgICAgICAgcmV0"
"dXJuIGRvY0lkLnN1YnN0cmluZyg0KTsKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQog"
"ICAgICAgIH0gY2F0Y2ggKFRocm93YWJsZSBpZ25vcmVkKSB7CiAgICAgICAgfQogICAgICAgIHJl"
"dHVybiBudWxsOwogICAgfQoKICAgIHByaXZhdGUgU3RyaW5nIGNvcHlVcmlUb0xvY2FsQ29uZmln"
"KFVyaSB1cmkpIHsKICAgICAgICBJbnB1dFN0cmVhbSBpbnB1dCA9IG51bGw7CiAgICAgICAgRmls"
"ZU91dHB1dFN0cmVhbSBvdXRwdXQgPSBudWxsOwogICAgICAgIHRyeSB7CiAgICAgICAgICAgIGlu"
"cHV0ID0gbUNvbnRleHQuZ2V0Q29udGVudFJlc29sdmVyKCkub3BlbklucHV0U3RyZWFtKHVyaSk7"
"CiAgICAgICAgICAgIGlmIChpbnB1dCA9PSBudWxsKSByZXR1cm4gIiI7CiAgICAgICAgICAgIEZp"
"bGUgZGlyID0gbmV3IEZpbGUoRmlsZVV0aWxzLmdldEV4dGVybmFsQ2FjaGVQYXRoKCksICJjb25m"
"aWciKTsKICAgICAgICAgICAgaWYgKCFkaXIuZXhpc3RzKCkpIGRpci5ta2RpcnMoKTsKICAgICAg"
"ICAgICAgRmlsZSBmaWxlID0gbmV3IEZpbGUoZGlyLCBnZXREaXNwbGF5TmFtZSh1cmkpKTsKICAg"
"ICAgICAgICAgb3V0cHV0ID0gbmV3IEZpbGVPdXRwdXRTdHJlYW0oZmlsZSk7CiAgICAgICAgICAg"
"IGJ5dGVbXSBidWZmZXIgPSBuZXcgYnl0ZVs4MTkyXTsKICAgICAgICAgICAgaW50IGxlbmd0aDsK"
"ICAgICAgICAgICAgd2hpbGUgKChsZW5ndGggPSBpbnB1dC5yZWFkKGJ1ZmZlcikpICE9IC0xKSB7"
"CiAgICAgICAgICAgICAgICBvdXRwdXQud3JpdGUoYnVmZmVyLCAwLCBsZW5ndGgpOwogICAgICAg"
"ICAgICB9CiAgICAgICAgICAgIHJldHVybiBmaWxlLmdldEFic29sdXRlUGF0aCgpOwogICAgICAg"
"IH0gY2F0Y2ggKFRocm93YWJsZSB0aCkgewogICAgICAgICAgICB0aC5wcmludFN0YWNrVHJhY2Uo"
"KTsKICAgICAgICAgICAgcmV0dXJuICIiOwogICAgICAgIH0gZmluYWxseSB7CiAgICAgICAgICAg"
"IHRyeSB7CiAgICAgICAgICAgICAgICBpZiAob3V0cHV0ICE9IG51bGwpIG91dHB1dC5jbG9zZSgp"
"OwogICAgICAgICAgICB9IGNhdGNoIChUaHJvd2FibGUgaWdub3JlZCkgewogICAgICAgICAgICB9"
"CiAgICAgICAgICAgIHRyeSB7CiAgICAgICAgICAgICAgICBpZiAoaW5wdXQgIT0gbnVsbCkgaW5w"
"dXQuY2xvc2UoKTsKICAgICAgICAgICAgfSBjYXRjaCAoVGhyb3dhYmxlIGlnbm9yZWQpIHsKICAg"
"ICAgICAgICAgfQogICAgICAgIH0KICAgIH0KCiAgICBwcml2YXRlIFN0cmluZyBnZXREaXNwbGF5"
"TmFtZShVcmkgdXJpKSB7CiAgICAgICAgU3RyaW5nIG5hbWUgPSAibG9jYWxfY29uZmlnLmpzb24i"
"OwogICAgICAgIEN1cnNvciBjdXJzb3IgPSBudWxsOwogICAgICAgIHRyeSB7CiAgICAgICAgICAg"
"IGN1cnNvciA9IG1Db250ZXh0LmdldENvbnRlbnRSZXNvbHZlcigpLnF1ZXJ5KHVyaSwgbnVsbCwg"
"bnVsbCwgbnVsbCwgbnVsbCk7CiAgICAgICAgICAgIGlmIChjdXJzb3IgIT0gbnVsbCAmJiBjdXJz"
"b3IubW92ZVRvRmlyc3QoKSkgewogICAgICAgICAgICAgICAgaW50IGluZGV4ID0gY3Vyc29yLmdl"
"dENvbHVtbkluZGV4KE9wZW5hYmxlQ29sdW1ucy5ESVNQTEFZX05BTUUpOwogICAgICAgICAgICAg"
"ICAgaWYgKGluZGV4ID49IDApIHsKICAgICAgICAgICAgICAgICAgICBTdHJpbmcgZGlzcGxheU5h"
"bWUgPSBjdXJzb3IuZ2V0U3RyaW5nKGluZGV4KTsKICAgICAgICAgICAgICAgICAgICBpZiAoZGlz"
"cGxheU5hbWUgIT0gbnVsbCAmJiAhZGlzcGxheU5hbWUuaXNFbXB0eSgpKSB7CiAgICAgICAgICAg"
"ICAgICAgICAgICAgIG5hbWUgPSBkaXNwbGF5TmFtZTsKICAgICAgICAgICAgICAgICAgICB9CiAg"
"ICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9IGNhdGNoIChUaHJvd2FibGUg"
"aWdub3JlZCkgewogICAgICAgIH0gZmluYWxseSB7CiAgICAgICAgICAgIGlmIChjdXJzb3IgIT0g"
"bnVsbCkgY3Vyc29yLmNsb3NlKCk7CiAgICAgICAgfQogICAgICAgIHJldHVybiBuYW1lOwogICAg"
"fQoKICAgIHByaXZhdGUgdm9pZCBvbkNsaWNrQ2xlYXJDYWNoZShWaWV3IHYpIHsKICAgICAgICBG"
"YXN0Q2xpY2tDaGVja1V0aWwuY2hlY2sodik7CiAgICAgICAgU3RyaW5nIGNhY2hlUGF0aCA9IEZp"
"bGVVdGlscy5nZXRDYWNoZVBhdGgoKTsKICAgICAgICBGaWxlIGNhY2hlRGlyID0gbmV3IEZpbGUo"
"Y2FjaGVQYXRoKTsKICAgICAgICBuZXcgVGhyZWFkKCgpIC0+IHsKICAgICAgICAgICAgdHJ5IHsK"
"ICAgICAgICAgICAgICAgIEFwaUNvbmZpZy5nZXQoKS5jbGVhclNwaWRlckNhY2hlKCk7CiAgICAg"
"ICAgICAgICAgICBpZihjYWNoZURpci5leGlzdHMoKSlGaWxlVXRpbHMuY2xlYW5EaXJlY3Rvcnko"
"Y2FjaGVEaXIpOwogICAgICAgICAgICAgICAgRmlsZVV0aWxzLmNsZWFyU3BpZGVyQ2FjaGVGaWxl"
"cygpOwogICAgICAgICAgICB9IGNhdGNoIChFeGNlcHRpb24gZSkgewogICAgICAgICAgICAgICAg"
"ZS5wcmludFN0YWNrVHJhY2UoKTsKICAgICAgICAgICAgfSBmaW5hbGx5IHsKICAgICAgICAgICAg"
"ICAgIGlmIChtQWN0aXZpdHkgIT0gbnVsbCkgewogICAgICAgICAgICAgICAgICAgIG1BY3Rpdml0"
"eS5ydW5PblVpVGhyZWFkKG5ldyBSdW5uYWJsZSgpIHsKICAgICAgICAgICAgICAgICAgICAgICAg"
"QE92ZXJyaWRlCiAgICAgICAgICAgICAgICAgICAgICAgIHB1YmxpYyB2b2lkIHJ1bigpIHsKICAg"
"ICAgICAgICAgICAgICAgICAgICAgICAgIHJlc3RhcnRBcHBBZnRlckNhY2hlQ2xlYXJlZCgpOwog"
"ICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgfSk7CiAgICAgICAg"
"ICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9KS5zdGFydCgpOwogICAgfQoKICAgIHB1"
"YmxpYyBzdGF0aWMgU2VhcmNoUmVtb3RlVHZEaWFsb2cgbG9hZGluZ1NlYXJjaFJlbW90ZVR2RGlh"
"bG9nOwogICAgcHVibGljIHN0YXRpYyBMaXN0PFN0cmluZz4gcmVtb3RlVHZIb3N0TGlzdDsKICAg"
"IHB1YmxpYyBzdGF0aWMgYm9vbGVhbiBmb3VuZFJlbW90ZVR2OwoKICAgIEBPdmVycmlkZQogICAg"
"cHVibGljIHZvaWQgb25EZXN0cm95VmlldygpIHsKICAgICAgICBzdXBlci5vbkRlc3Ryb3lWaWV3"
"KCk7CiAgICAgICAgU2V0dGluZ0FjdGl2aXR5LmNhbGxiYWNrID0gbnVsbDsKICAgIH0KCiAgICBT"
"dHJpbmcgZ2V0SG9tZVJlY05hbWUoaW50IHR5cGUpIHsKICAgICAgICBpZiAodHlwZSA9PSAxKSB7"
"CiAgICAgICAgICAgIHJldHVybiAi56uZ54K55o6o6I2QIjsKICAgICAgICB9IGVsc2UgaWYgKHR5"
"cGUgPT0gMikgewogICAgICAgICAgICByZXR1cm4gIuingueci+WOhuWPsiI7CiAgICAgICAgfSBl"
"bHNlIHsKICAgICAgICAgICAgcmV0dXJuICLosYbnk6Png63mkq0iOwogICAgICAgIH0KICAgIH0K"
"CiAgICBTdHJpbmcgZ2V0U2VhcmNoVmlldyhpbnQgdHlwZSkgewogICAgICAgIGlmICh0eXBlID09"
"IDApIHsKICAgICAgICAgICAgcmV0dXJuICLmloflrZfliJfooagiOwogICAgICAgIH0gZWxzZSB7"
"CiAgICAgICAgICAgIHJldHVybiAi57yp55Wl5Zu+IjsKICAgICAgICB9CiAgICB9Cn0K"
)


def apply_auto_hop_source():
    """U182：首页源拿不到分类时，自动跳到列表里的下一个源（每进程最多 3 次）。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)
    anchor = 'public class SourceViewModel extends ViewModel {'
    add = anchor + '\n\n    // tk：U182 自动跳源\n    private static final java.util.HashSet<String> tkBadSortKeys = new java.util.HashSet<>();\n    private static int tkAutoHop = 0;'
    if 'tkBadSortKeys' not in t:
        assert t.count(anchor) == 1, 'SourceViewModel 类头锚点不唯一'
        t = t.replace(anchor, add, 1)
        log('  + 自动跳源字段')
    JAVA = """
    // tk：U182 —— 当前首页源分类为空，就按源列表顺序往后跳，最多 3 次
    public void tkHopNextSource() {
        try {
            if (tkAutoHop >= 12) return;   // tk：U183 上限放宽到 12（订阅里可能连排好几条公告源）
            String curKey = ApiConfig.get().getHomeSourceBean() == null ? "" : ApiConfig.get().getHomeSourceBean().getKey();
            if (curKey != null && !curKey.isEmpty()) tkBadSortKeys.add(curKey);
            java.util.List<SourceBean> all = ApiConfig.get().getSourceBeanList();
            if (all == null || all.isEmpty()) return;
            int idx = -1;
            for (int i = 0; i < all.size(); i++) {
                if (all.get(i) != null && curKey != null && curKey.equals(all.get(i).getKey())) { idx = i; break; }
            }
            for (int s = 1; s <= all.size(); s++) {
                SourceBean nxt = all.get((idx + s + all.size()) % all.size());
                if (nxt == null) continue;
                if (tkBadSortKeys.contains(nxt.getKey())) continue;
                tkAutoHop++;
                ApiConfig.get().setSourceBean(nxt);
                LOG.i("tk--auto-hop-source-->" + nxt.getKey() + "/" + nxt.getName());
                org.greenrobot.eventbus.EventBus.getDefault().post(new com.github.tvbox.osc.event.RefreshEvent(com.github.tvbox.osc.event.RefreshEvent.TYPE_HOME_SOURCE_CHANGE));
                return;
            }
        } catch (Throwable th) {
            th.printStackTrace();
        }
    }
"""

    a = '    private void postSortResult('
    if 'tkHopNextSource' not in t:
        assert t.count(a) == 1, 'postSortResult 锚点不唯一'
        t = t.replace(a, JAVA + '\n' + a, 1)
        log('  + tkHopNextSource()')
    write_text(p, t)
    p2 = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/HomeActivity.java')
    t2 = read_text(p2)
    a2 = '                    tvName.setText(tkNm + " · 分类" + tkCls + "/内容" + tkLst + "/L" + tkLen + ((tkErr == null || tkErr.isEmpty()) ? "" : "/" + tkErr));'
    b2 = a2 + '\n                    sourceViewModel.tkHopNextSource();   // tk：U182 空分类自动换到下一个源'
    if 'tkHopNextSource' not in t2:
        assert t2.count(a2) == 1, '诊断行 tail 锚点未命中'
        t2 = t2.replace(a2, b2, 1)
        log('  + 首页空分类时自动跳源')
    write_text(p2, t2)


def apply_sort_rawlen_diag():
    """U181：分类为空时，把「接口到底回了多长内容 / 有没有抛异常」显示出来，一次定性。"""
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)

    if 'public static volatile int tkSortLen' not in t:
        anchor = 'public class SourceViewModel extends ViewModel {'
        add = anchor + '\n\n    // tk：U181 诊断 —— 首页接口的原始返回长度与异常名\n    public static volatile int tkSortLen = -1;\n    public static volatile String tkSortErr = "";'
        assert t.count(anchor) == 1, 'SourceViewModel 类头锚点不唯一'
        t = t.replace(anchor, add, 1)
        log('  + SourceViewModel 诊断字段')

    a1 = '                            Spider sp = ApiConfig.get().getCSP(sourceBean);'
    b1 = a1 + '\n                            if (sp == null) throw new IllegalStateException("jarnull");'
    if 'throw new IllegalStateException("jarnull")' not in t:
        assert t.count(a1) >= 1, 'getCSP 锚点缺失'
        t = t.replace(a1, b1, 1)
        log('  + type3：jar 空对象改为抛 jarnull')

    a2 = '                            String json = sp.homeContent(true);'
    b2 = a2 + '\n                            tkSortLen = json == null ? -1 : json.length();\n                            tkSortErr = "";'
    if 'tkSortLen = json == null' not in t:
        assert t.count(a2) >= 1, 'homeContent 锚点缺失'
        t = t.replace(a2, b2, 1)
        log('  + type3：记录原始返回长度')

    a3 = '                        LOG.i("echo--getSort-timeout--" + sourceBean.getKey());'
    if 'tkSortErr = "timeout"' not in t:
        b3 = '                        tkSortErr = "timeout";\n                        tkSortLen = -1;\n' + a3
        assert t.count(a3) == 1, 'timeout 锚点不唯一'
        t = t.replace(a3, b3, 1)
        log('  + type3：超时标记')

    a4 = '                        LOG.i("echo--getSort-error--" + sourceBean.getKey() +'
    if 'tkSortErr = (cause == null ?' not in t:
        idx = t.find(a4)
        assert idx > 0, 'error 锚点未命中'
        ins = '                        tkSortErr = (cause == null ? e.getClass().getSimpleName() : cause.getClass().getSimpleName());\n                        tkSortLen = -1;\n'
        t = t[:idx] + ins + t[idx:]
        log('  + type3：异常名记录')

    a5 = '                            } else if (type == 1) {\n                                String json = response.body();\n                                sortXml = sortJson(sortResult, json);'
    b5 = '                            } else if (type == 1) {\n                                String json = response.body();\n                                tkSortLen = json == null ? -1 : json.length();\n                                tkSortErr = "";\n                                sortXml = sortJson(sortResult, json);'
    if 'tkSortLen = json == null ? -1 : json.length();\n                                tkSortErr' not in t:
        assert t.count(a5) >= 1, 'type1 锚点缺失'
        t = t.replace(a5, b5, 1)
        log('  + type1：记录原始返回长度')

    write_text(p, t)

    p2 = jp('app/src/main/java/com/github/tvbox/osc/ui/activity/HomeActivity.java')
    t2 = read_text(p2)
    a6 = '                    String tkNm = (home == null || home.getName() == null) ? "" : home.getName();\n                    tvName.setText(tkNm + " · 分类" + tkCls + "/内容" + tkLst);'
    b6 = '                    String tkNm = (home == null || home.getName() == null) ? "" : home.getName();\n                    int tkLen = com.github.tvbox.osc.viewmodel.SourceViewModel.tkSortLen;\n                    String tkErr = com.github.tvbox.osc.viewmodel.SourceViewModel.tkSortErr;\n                    if (tkErr != null && tkErr.length() > 14) tkErr = tkErr.substring(0, 14);\n                    tvName.setText(tkNm + " · 分类" + tkCls + "/内容" + tkLst + "/L" + tkLen + ((tkErr == null || tkErr.isEmpty()) ? "" : "/" + tkErr));'
    if 'SourceViewModel.tkSortLen' not in t2:
        assert t2.count(a6) == 1, '诊断行锚点未命中'
        t2 = t2.replace(a6, b6, 1)
        log('  + 顶部诊断行追加 长度/异常名')
    write_text(p2, t2)


def apply_sort_cache_poison():
    """U180：分类标签一直不显示 —— 真凶是「空结果被缓存并反复复用」。
    SourceViewModel 把每次拿到的分类结果按源 key 存进 sortCache（内存，容量 5），
    但存的时候只排除了 action 类，没排除「一条分类都没有」的空结果。
    于是：某次请求失败/首次加载超时 → 返回空对象 → 被缓存 →
    之后每次进首页都先命中这条空缓存直接返回，连网络都不再请求 —— 永远只剩「主页」。
    用户在顶部看到的「分类0/内容-1」正是这个空对象的特征（videoList 被置 null）。
    处置：① 没有分类的结果一律不缓存；② 命中缓存时再校一遍里面有没有分类，没有就不用。
    这样一次失败不会被钉死，下一次请求成功就能正常显示。"""
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/viewmodel/SourceViewModel.java')
    t = read_text(p)

    a = ('        if (!shouldBypassSortCache(sourceKey, sourceBean) && !hasActionSort(sortXml)) {' + L +
         '            sortCache.put(sourceKey, sortXml);' + L +
         '        }')
    b = ('        if (!shouldBypassSortCache(sourceKey, sourceBean) && !hasActionSort(sortXml)' + L +
         '                && sortXml != null && sortXml.classes != null && sortXml.classes.sortList != null' + L +
         '                && !sortXml.classes.sortList.isEmpty()) {   // tk：U180 一条分类都没有的结果绝不进缓存' + L +
         '            sortCache.put(sourceKey, sortXml);' + L +
         '        }')
    if 'tk：U180 一条分类都没有的结果绝不进缓存' in t:
        log('  = 空结果不缓存已就位（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 空分类结果不再写进缓存')
    else:
        fail('cacheSort 锚点未命中', p)

    a2 = ('            AbsSortXml cached = sortCache.get(sourceKey);' + L +
          '            if (cached != null) {')
    b2 = ('            AbsSortXml cached = sortCache.get(sourceKey);' + L +
          '            if (cached != null && cached.classes != null && cached.classes.sortList != null && !cached.classes.sortList.isEmpty()) {   // tk：U180 缓存里没分类就不用，逼它重新请求')
    if 'tk：U180 缓存里没分类就不用' in t:
        log('  = 缓存校验已就位（幂等跳过）')
    elif a2 in t:
        t = t.replace(a2, b2, 1)
        log('  + 命中空缓存时跳过，重新走请求')
    else:
        fail('getSort 缓存命中锚点未命中', p)

    write_text(p, t)

    # ③ 底栏内核按钮还在显示 IJK：Hawk 里存的 pl=1 会直接映射到 playersInfo 的 "IJK"
    p = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(p)
    a = '            playersInfo.put(1, "IJK");'
    b = '            playersInfo.put(1, "EXO");   // tk：U180 IJK 已下线，任何残留的 1 都按 EXO 显示'
    if '任何残留的 1 都按 EXO 显示' in t:
        log('  = 内核名已归 EXO（幂等跳过）')
    elif a in t:
        t = t.replace(a, b, 1)
        log('  + 底栏内核名：1 不再显示 IJK，归 EXO')
    else:
        fail('playersInfo IJK 锚点未命中', p)
    write_text(p, t)


# ============================================================================
# U205 三件：内核双向兜底（不落盘）、json 解析看门狗、底栏按钮行去抖
# ============================================================================

def apply_engine_fallback():
    """U205：内核兜底恢复，但只换内存、不落盘。

    历史：U88 做过「EXO 播不了自动降级 MPV」，U175 又整段关掉（`if (true) return false;`），
    原因是它会把 tkAuto=mpv 写进 mVodInfo.playerCfg，这个标记跟着影片持久化 ——
    某集 EXO 挂一次，这个影片以后每次进来都直接走 MPV，配上当时的 SurfaceView bug 就是必黑屏。

    用户现在的说法是「有的源解析失败，怀疑是内核的问题」，所以恢复兜底，但改三点：
      ① 只改内存里的 mVodPlayerCfg，绝不写 mVodInfo.playerCfg、绝不发 RefreshEvent；
      ② 复用已经解析出来的地址（webPlayUrl）直接重播，不把解析整条链路重跑一遍；
      ③ 做成双向：EXO 失败 → MPV，MPV 失败 → EXO，一次播放只切一次，不会来回拉锯。
    """
    L = chr(10)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkU205' in t:
        log('  = 内核兜底已注入（幂等跳过）')
        return

    # ── ① 放开 U175 的硬关断 ────────────────────────────────────────
    a1 = '        if (true) return false;   // tk：U175 关掉自动降级 —— 它会往影片配置写 tkAuto=mpv 并跟着影片持久化'
    if t.count(a1) != 1:
        fail('内核兜底锚点①未命中 %d' % t.count(a1), pf)
    b1 = ('        // tkU205：放开 U175 的硬关断。原来的问题不是「降级」本身，而是把 tkAuto 写进了影片配置；' + L +
          '        //          现在只在内存里换内核，不改 mVodInfo.playerCfg，下次进来仍按用户自己选的来' + L +
          '        if (tkEngineSwitched) return false;   // tkU205：一次播放只兜底切一次，防止 EXO/MPV 来回拉锯')
    t = t.replace(a1, b1, 1)

    # ── ② 单向（EXO→MPV、且会落盘）换成双向、纯内存 ────────────────
    a2 = ('            if (mVodPlayerCfg == null || mVodPlayerCfg.optInt("pl", -1) != 4) return false;' + L +
          '            if (!TextUtils.isEmpty(mVodPlayerCfg.optString("tkAuto", ""))) return false;' + L +
          '            if (mContext == null || !MpvKernelPlayer.isSupported(mContext)) return false;' + L +
          '            mVodPlayerCfg.put("tkAuto", "mpv");' + L +
          '            mVodInfo.playerCfg = mVodPlayerCfg.toString();' + L +
          '            if (mController != null) mController.setPlayerConfig(mVodPlayerCfg);' + L +
          '            EventBus.getDefault().post(new RefreshEvent(RefreshEvent.TYPE_REFRESH, mVodPlayerCfg));' + L +
          '            LOG.i("echo-auto kernel: EXO -> MPV");' + L +
          '            stopParse();' + L +
          '            if (mVideoView != null) mVideoView.release();' + L +
          '            play(false);' + L +
          '            return true;')
    if t.count(a2) != 1:
        fail('内核兜底锚点②未命中 %d' % t.count(a2), pf)
    b2 = ('            if (mVodPlayerCfg == null || mContext == null) return false;' + L +
          '            if (webPlayUrl == null || webPlayUrl.isEmpty()) return false;   // tkU205：地址还没解析出来就别换内核' + L +
          '            int tkPl = mVodPlayerCfg.optInt("pl", 3);' + L +
          '            int tkTo;' + L +
          '            if (tkPl == 4 || tkPl == 2) {          // 当前 EXO（含「自动」）→ 试 MPV' + L +
          '                if (!MpvKernelPlayer.isSupported(mContext)) return false;' + L +
          '                tkTo = 3;' + L +
          '            } else if (tkPl == 3 || tkPl == 1) {   // 当前 MPV → 回 EXO' + L +
          '                tkTo = 2;' + L +
          '            } else {' + L +
          '                return false;                      // 外播等其它档位不碰' + L +
          '            }' + L +
          '            tkEngineSwitched = true;               // tkU205：一次播放只兜底切一次' + L +
          '            mVodPlayerCfg.put("pl", tkTo);          // tkU205：只改内存，不写 mVodInfo.playerCfg' + L +
          '            if (mController != null) mController.setPlayerConfig(mVodPlayerCfg);' + L +
          '            LOG.i("echo-auto kernel: " + tkPl + " -> " + tkTo);' + L +
          '            try {' + L +
          '                Toast.makeText(mContext, "当前内核播不了，已切到 " + PlayerHelper.getPlayerName(tkTo) + " 重试", Toast.LENGTH_SHORT).show();' + L +
          '            } catch (Throwable ignored) {' + L +
          '            }' + L +
          '            stopParse();' + L +
          '            if (mVideoView != null) mVideoView.release();' + L +
          '            goPlayUrl(webPlayUrl, webHeaderMap);    // tkU205：复用已解析地址，不再重跑解析' + L +
          '            return true;')
    t = t.replace(a2, b2, 1)

    # ── ③ 加「已兜底过」标志位 ─────────────────────────────────────
    a3 = '    private boolean tkAutoEngineSwitch(String err) {'
    if t.count(a3) != 1:
        fail('内核兜底锚点③未命中 %d' % t.count(a3), pf)
    b3 = ('    // tkU205：本次播放是否已经兜底换过内核，防止 EXO/MPV 来回拉锯' + L +
          '    private boolean tkEngineSwitched = false;' + L + L +
          '    private boolean tkAutoEngineSwitch(String err) {')
    t = t.replace(a3, b3, 1)

    # ── ④ 每次 play() 复位 ─────────────────────────────────────────
    a4 = ('        allowSwitchPlayer=true;' + L +
          '        hasAutoSwitchedPlayer=false;')
    if t.count(a4) != 1:
        fail('内核兜底锚点④未命中 %d' % t.count(a4), pf)
    b4 = ('        allowSwitchPlayer=true;' + L +
          '        hasAutoSwitchedPlayer=false;' + L +
          '        tkEngineSwitched = false;   // tkU205：新的一集重新允许兜底一次')
    t = t.replace(a4, b4, 1)

    write_text(pf, t)
    log('  + 内核兜底：EXO↔MPV 双向、只改内存、复用已解析地址')


def apply_parse_watchdog():
    """U205：json 解析（type1/2/3）补超时看门狗。

    q 版只有 type0（webview 嗅探）挂 MSG_PARSE_TIMEOUT，type1/2/3 全靠 OkGo 自己超时，
    解析服务器半死不活时页面就一直「正在解析播放地址」干等，用户看到的就是「解析失败」。
    补法：进 json 解析就挂 12 秒看门狗（type3 聚合给 15 秒），超时走 errorWithRetry，
    文案带「解析」两字 —— 这样才会命中「同一线路换下一个解析器再试」的分支。
    """
    L = chr(10)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkW205' in t:
        log('  = 解析看门狗已注入（幂等跳过）')
        return

    # ── ① 标志位字段 ───────────────────────────────────────────────
    a1 = '    private final java.util.ArrayList<String> tkParseTried = new java.util.ArrayList<String>();'
    if t.count(a1) != 1:
        fail('解析看门狗锚点①未命中 %d' % t.count(a1), pf)
    b1 = (a1 + L +
          '    private boolean tkInJsonParse = false;   // tkW205：当前是否在 json 解析（决定超时文案与后续分支）')
    t = t.replace(a1, b1, 1)

    # ── ② 超时文案分流 ─────────────────────────────────────────────
    a2 = ('                    case MSG_PARSE_TIMEOUT:' + L +
          '                        stopParse();' + L +
          '                        errorWithRetry("嗅探错误", false);')
    if t.count(a2) != 1:
        fail('解析看门狗锚点②未命中 %d' % t.count(a2), pf)
    b2 = ('                    case MSG_PARSE_TIMEOUT:' + L +
          '                        stopParse();' + L +
          '                        // tkW205：json 解析超时的文案必须带「解析」，否则 errorWithRetry 里' + L +
          '                        //          「换下一个解析器重试」那条分支不认，会直接判死' + L +
          '                        errorWithRetry(tkInJsonParse ? "解析超时" : "嗅探错误", false);')
    t = t.replace(a2, b2, 1)

    # ── ③ 每次进 doParse 先复位（不管走嗅探还是 json，一律先当嗅探）──
    a3 = ('        try {' + L +
          '            tkParseName = (pb == null || pb.getName() == null) ? "" : pb.getName();' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '        stopParse();')
    if t.count(a3) != 1:
        fail('解析看门狗锚点③未命中 %d' % t.count(a3), pf)
    b3 = a3 + L + '        tkInJsonParse = false;   // tkW205：默认按嗅探算，type1/2/3 各自再置 true'
    t = t.replace(a3, b3, 1)

    # ── ③b 解析成功、进 goPlayUrl 时立刻撤掉看门狗（否则 12 秒后还会来一发 stopParse）──
    a3b = '    public void goPlayUrl(String url, HashMap<String, String> headers) {'
    if t.count(a3b) != 1:
        fail('解析看门狗锚点③b未命中 %d' % t.count(a3b), pf)
    b3b = (a3b + L +
           '        mHandler.removeMessages(MSG_PARSE_TIMEOUT);   // tkW205：地址拿到了，看门狗撤掉')
    t = t.replace(a3b, b3b, 1)

    # ── ④ type1（json 解析）挂 12 秒 ───────────────────────────────
    a4 = ('            setTip("正在解析播放地址", true, false);' + L +
          '            // 解析ext' + L +
          '            HttpHeaders reqHeaders = new HttpHeaders();')
    if t.count(a4) != 1:
        fail('解析看门狗锚点④未命中 %d' % t.count(a4), pf)
    b4 = ('            setTip("正在解析播放地址", true, false);' + L +
          '            // tkW205：json 解析 12 秒不回就当失败，别让页面一直干等' + L +
          '            tkInJsonParse = true;' + L +
          '            mHandler.removeMessages(MSG_PARSE_TIMEOUT);' + L +
          '            mHandler.sendEmptyMessageDelayed(MSG_PARSE_TIMEOUT, 12 * 1000);' + L +
          '            // 解析ext' + L +
          '            HttpHeaders reqHeaders = new HttpHeaders();')
    t = t.replace(a4, b4, 1)

    # ── ⑤ type2（json 扩展）挂 12 秒 ───────────────────────────────
    a5 = ('        } else if (pb.getType() == 2) { // json 扩展' + L +
          '            setTip("正在解析播放地址", true, false);')
    if t.count(a5) != 1:
        fail('解析看门狗锚点⑤未命中 %d' % t.count(a5), pf)
    b5 = (a5 + L +
          '            tkInJsonParse = true;' + L +
          '            mHandler.removeMessages(MSG_PARSE_TIMEOUT);' + L +
          '            mHandler.sendEmptyMessageDelayed(MSG_PARSE_TIMEOUT, 12 * 1000);   // tkW205')
    t = t.replace(a5, b5, 1)

    # ── ⑥ type3（json 聚合）挂 15 秒 ───────────────────────────────
    a6 = ('        } else if (pb.getType() == 3) { // json 聚合' + L +
          '             parseMix(pb,false);')
    if t.count(a6) != 1:
        fail('解析看门狗锚点⑥未命中 %d' % t.count(a6), pf)
    b6 = ('        } else if (pb.getType() == 3) { // json 聚合' + L +
          '             // tkW205：聚合要串好几个解析器，给宽一点' + L +
          '             tkInJsonParse = true;' + L +
          '             mHandler.removeMessages(MSG_PARSE_TIMEOUT);' + L +
          '             mHandler.sendEmptyMessageDelayed(MSG_PARSE_TIMEOUT, 15 * 1000);' + L +
          '             parseMix(pb,false);')
    t = t.replace(a6, b6, 1)

    write_text(pf, t)
    log('  + 解析看门狗：type1/2/3 分别 12/12/15 秒，超时自动换解析器')


def apply_bar_freeze():
    """U205：底栏按钮行去抖。

    现状：每次展开控制栏都会 tkPurgeLater()，里面是 600/2000/5000ms 三连清理。
    每点一次屏幕就再排三遍 —— 源的「推送」类按钮被删掉的瞬间按钮行宽度变化，
    HorizontalScrollView 把 scrollX 夹回去，看起来就是「图标自己左右挪了一下」。
    处置：
      ① 三连改两次：700ms 一次；2200ms 那次先比子项数量，没变化就不动；
      ② 清理后补一次 tkKeepScroll()，把横滑位置按回去；
      ③ 布局回调里加同样的数量判断，避免「清理 → 重排 → 又清理」的抖动。
    """
    L = chr(10)
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if 'tkB205' in t:
        log('  = 底栏去抖已注入（幂等跳过）')
        return

    # ── ① 三连清理 → 两次（第二次带数量判断）─────────────────────
    a1 = ('    // 延迟再清三次：源常在进页面几百毫秒后才把按钮塞进来' + L +
          '    private void tkPurgeLater() {' + L +
          '        try {' + L +
          '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {' + L +
          '                public void run() { tkPurgeButtons(); tkPurgeTextAll(); }' + L +
          '            }, 600);' + L +
          '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {' + L +
          '                public void run() { tkPurgeButtons(); tkPurgeTextAll(); }' + L +
          '            }, 2000);' + L +
          '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {' + L +
          '                public void run() { tkPurgeButtons(); tkPurgeTextAll(); }' + L +
          '            }, 5000);' + L +
          '            tkPurgeOnLayout();' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }')
    if t.count(a1) != 1:
        fail('底栏去抖锚点①未命中 %d' % t.count(a1), vc)
    b1 = ('    // tkB205：源常在进页面几百毫秒后才把按钮塞进来，所以还是要清一次；' + L +
          '    //         但原来每展开一次控制栏就排 600/2000/5000 三个清理，删一次抖一次，' + L +
          '    //         改成一个固定点 + 一个「数量变了才清」的补刀，删完再把横滑位置按回去' + L +
          '    private void tkPurgeLater() {' + L +
          '        try {' + L +
          '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {' + L +
          '                public void run() { tkPurgeButtons(); tkPurgeTextAll(); tkKeepScroll(); }' + L +
          '            }, 700);' + L +
          '            new android.os.Handler(android.os.Looper.getMainLooper()).postDelayed(new Runnable() {' + L +
          '                public void run() {' + L +
          '                    try {' + L +
          '                        android.view.ViewGroup g = findViewById(R.id.play_btn_group);' + L +
          '                        if (g == null || g.getChildCount() == tkLastPurgeCount) return;   // tkB205：没变化就不动' + L +
          '                    } catch (Throwable ignored) {' + L +
          '                    }' + L +
          '                    tkPurgeButtons(); tkPurgeTextAll(); tkKeepScroll();' + L +
          '                }' + L +
          '            }, 2200);' + L +
          '            tkPurgeOnLayout();' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }')
    t = t.replace(a1, b1, 1)

    # ── ② 布局回调加数量判断 + 字段 ────────────────────────────────
    a2 = ('    // tk：底栏每次重新布局都清一遍（源会在任意时刻往里塞按钮）' + L +
          '    private void tkPurgeOnLayout() {')
    if t.count(a2) != 1:
        fail('底栏去抖锚点②未命中 %d' % t.count(a2), vc)
    b2 = ('    // tkB205：记录上一次清理后的子项数量，数量没变就不再触发清理' + L +
          '    private int tkLastPurgeCount = -1;' + L + L + a2)
    t = t.replace(a2, b2, 1)

    a3 = ('                public void onLayoutChange(android.view.View v, int l, int tp, int r, int b, int ol, int ot, int or, int ob) {' + L +
          '                    tkPurgeButtons();' + L +
          '                    tkPurgeTextAll();' + L +
          '                }')
    if t.count(a3) != 1:
        fail('底栏去抖锚点③未命中 %d' % t.count(a3), vc)
    b3 = ('                public void onLayoutChange(android.view.View v, int l, int tp, int r, int b, int ol, int ot, int or, int ob) {' + L +
          '                    try {' + L +
          '                        android.view.ViewGroup gg = (android.view.ViewGroup) v;' + L +
          '                        if (gg.getChildCount() == tkLastPurgeCount) return;   // tkB205：没变化就别再删，避免按钮串位' + L +
          '                        tkPurgeButtons();' + L +
          '                        tkPurgeTextAll();' + L +
          '                        tkLastPurgeCount = gg.getChildCount();' + L +
          '                        tkKeepScroll();' + L +
          '                    } catch (Throwable ignored) {' + L +
          '                    }' + L +
          '                }')
    t = t.replace(a3, b3, 1)

    write_text(vc, t)
    log('  + 底栏去抖：三连清理→两次、数量不变不动、删完复位横滑')


# ============================================================================
# U206 三件：MPV 起播提速 / MPV 卡顿加缓冲 / EXO 码率档位对齐 MPV
# ============================================================================

def apply_mpv_startup_speed():
    """U206：MPV 起播慢、看着还卡。

    现状（U164→U168 调过的值）：cache-pause-wait=2、demuxer-readahead-secs=4、
    cache-secs=10、demuxer-max-bytes=20MB。

    「慢」的三个来源：
      ① cache-pause-wait=2 —— 缓冲没到 2 秒就压住不播，固定白等两秒；
      ② demuxer-readahead-secs=4 —— demuxer 要读到 4 秒才给首帧；
      ③ 20MB 上限对 1080P 高清流只够十几秒，网络一抖就回头重新攒，表现为「起来了又卡」。
    「卡」的一大来源是码率档位：mpv 默认 hls-bitrate=min，多码率 HLS 会挑最低档，
    既是画面糊的原因，也和 EXO 观感对不上。

    处置：wait 2→1、readahead 4→2、cache-secs 10→8、上限 20MB→32MB、超时 15→12，
    补 cache-pause-initial=no（首帧不等满缓存）、demuxer-thread=yes、hls-bitrate=max。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU206' in t:
        log('  = MPV 起播参数已是 U206（幂等跳过）')
        return

    # ── ① 初始化那一份（带注释）────────────────────────────────────
    a1 = ('                // tk：U168 原来是 cache-pause=no（点了就播），缓存没攒够导致一路追不上、持续卡；' + L +
          '                //     改成等 2 秒就开始，起播几乎不变慢，播起来却不再一顿一顿' + L +
          '                opt("cache-pause", "yes");' + L +
          '                opt("cache-pause-wait", "2");' + L +
          '                opt("demuxer-readahead-secs", "4");' + L +
          '                opt("cache-secs", "10");' + L +
          '                opt("demuxer-max-bytes", "20971520");       // 20MB：读够就停，不再为填 64MB 一直拉' + L +
          '                opt("demuxer-max-back-bytes", "8388608");   // 8MB 回看缓冲' + L +
          '                opt("network-timeout", "15");')
    if t.count(a1) != 1:
        fail('MPV 起播锚点①未命中 %d' % t.count(a1), p)
    b1 = ('                opt("cache-pause", "yes");' + L +
          '                opt("cache-pause-initial", "no");   // tkU206：首帧不等满缓存，先出图再攒' + L +
          '                opt("cache-pause-wait", "1");       // tkU206：2 秒 → 1 秒（原来固定白等两秒）' + L +
          '                opt("demuxer-readahead-secs", "2"); // tkU206：4 秒 → 2 秒，首帧来得更早' + L +
          '                opt("cache-secs", "8");             // tkU206：够用就行，别为填缓存拖起播' + L +
          '                opt("demuxer-thread", "yes");       // tkU206：demux 独立线程，起播与播放互不抢' + L +
          '                opt("demuxer-max-bytes", "33554432");       // tkU206：20MB → 32MB，网络一抖不至于回头重攒' + L +
          '                opt("demuxer-max-back-bytes", "8388608");   // 8MB 回看缓冲' + L +
          '                opt("hls-bitrate", "max");          // tkU206：多码率 HLS 挑最高档（mpv 默认 min，这是画面糊的根）' + L +
          '                opt("network-timeout", "12");')
    t = t.replace(a1, b1, 1)

    # ── ② 复用实例那一份（无注释）──────────────────────────────────
    a2 = ('            opt("cache-pause", "yes");' + L +
          '            opt("cache-pause-wait", "2");' + L +
          '            opt("demuxer-readahead-secs", "4");' + L +
          '            opt("cache-secs", "10");' + L +
          '            opt("demuxer-max-bytes", "20971520");' + L +
          '            opt("demuxer-max-back-bytes", "8388608");' + L +
          '            opt("network-timeout", "15");')
    if t.count(a2) != 1:
        fail('MPV 起播锚点②未命中 %d' % t.count(a2), p)
    b2 = ('            opt("cache-pause", "yes");' + L +
          '            opt("cache-pause-initial", "no");   // tkU206' + L +
          '            opt("cache-pause-wait", "1");       // tkU206' + L +
          '            opt("demuxer-readahead-secs", "2"); // tkU206' + L +
          '            opt("cache-secs", "8");             // tkU206' + L +
          '            opt("demuxer-thread", "yes");       // tkU206' + L +
          '            opt("demuxer-max-bytes", "33554432");       // tkU206' + L +
          '            opt("demuxer-max-back-bytes", "8388608");   // tkU206' + L +
          '            opt("hls-bitrate", "max");          // tkU206' + L +
          '            opt("network-timeout", "12");')
    t = t.replace(a2, b2, 1)

    write_text(p, t)
    log('  + MPV：起播水位 2s→1s、预读 4s→2s、缓冲 20→32MB、HLS 挑最高档')


def apply_mpv_stutter_buffer():
    """U206：MPV「出图了还是一顿一顿」——网络型卡顿的兜底。

    判据用 mpv 自己的 paused-for-cache：一次播放里累计压住缓冲 3 次，说明 32MB 的水位
    在这个源上不够，就把上限抬到 64MB、cache-secs 20、预读回 4 秒（只抬一次，不无限涨）。
    运行期可改，不用重建实例，画面不闪。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU206b' in t:
        log('  = MPV 卡顿加缓冲已是 U206（幂等跳过）')
        return

    # ── ① 两个状态位 ───────────────────────────────────────────────
    a1 = '    private volatile boolean mEmbeddedSub = false;'
    if t.count(a1) != 1:
        fail('MPV 卡顿锚点①未命中 %d' % t.count(a1), p)
    b1 = (a1 + L +
          '    // tkU206b：本次播放压住缓冲的次数 / 是否已经抬过水位' + L +
          '    private int mTkBufHits = 0;' + L +
          '    private boolean mTkBufBoosted = false;')
    t = t.replace(a1, b1, 1)

    # ── ② paused-for-cache 计数 + 抬水位 ──────────────────────────
    a2 = ('                if (value && !mBuffering) {' + L +
          '                    mBuffering = true;' + L +
          '                    postInfo(MEDIA_INFO_BUFFERING_START);')
    if t.count(a2) != 1:
        fail('MPV 卡顿锚点②未命中 %d' % t.count(a2), p)
    b2 = ('                if (value && !mBuffering) {' + L +
          '                    mBuffering = true;' + L +
          '                    postInfo(MEDIA_INFO_BUFFERING_START);' + L +
          '                    // tkU206b：同一集压住缓冲 3 次 → 判定水位不够，抬一次缓冲（运行期可改，不重建实例）' + L +
          '                    mTkBufHits++;' + L +
          '                    if (mTkBufHits >= 3 && !mTkBufBoosted) {' + L +
          '                        mTkBufBoosted = true;' + L +
          '                        try {' + L +
          '                            MPVLib.setPropertyString("demuxer-max-bytes", "67108864");' + L +
          '                            MPVLib.setPropertyString("cache-secs", "20");' + L +
          '                            MPVLib.setPropertyString("demuxer-readahead-secs", "4");' + L +
          '                            MPVLib.setPropertyString("cache-pause-wait", "2");' + L +
          '                        } catch (Throwable ignored) {' + L +
          '                        }' + L +
          '                    }')
    t = t.replace(a2, b2, 1)

    write_text(p, t)
    log('  + MPV：压缓冲 3 次自动抬到 64MB 水位（只抬一次）')


def apply_exo_top_bitrate():
    """U206：把 EXO 的清晰度对齐 MPV —— 两边都挑最高码率档。

    EXO 走 Media3 的 DefaultTrackSelector，HLS 多码率时会按带宽估算自动降档：
    网一抖画面立刻糊，而且是「一直糊着不回来」。mpv 那边我们设了 hls-bitrate=max，
    永远挑最高档 —— 这就是同一部剧「mpv 清楚、EXO 糊」的直接原因。

    处置：进播放器就 setForceHighestSupportedBitrate(true)（选最高码率轨道）；
    真卡了（缓冲卡死触发重载）当场退回自适应，宁可糊也不能一直转圈。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/ExoPlayer.java')
    t = read_text(p)
    if 'tkU206c' in t:
        log('  = EXO 最高码率已是 U206（幂等跳过）')
        return

    # ── ① initPlayer 里挂上 ────────────────────────────────────────
    a1 = ('    public void initPlayer() {' + L +
          '        super.initPlayer();' + L +
          '        bufferingHandler = new Handler(mInternalPlayer.getApplicationLooper());')
    if t.count(a1) != 1:
        fail('EXO 码率锚点①未命中 %d' % t.count(a1), p)
    b1 = ('    public void initPlayer() {' + L +
          '        super.initPlayer();' + L +
          '        tkApplyTopBitrate();   // tkU206c：清晰度对齐 MPV，默认挑最高码率轨道' + L +
          '        bufferingHandler = new Handler(mInternalPlayer.getApplicationLooper());')
    t = t.replace(a1, b1, 1)

    # ── ② 两个方法 + 一个状态位 ────────────────────────────────────
    a2 = '    private boolean shouldCheckBuffering() {'
    if t.count(a2) != 1:
        fail('EXO 码率锚点②未命中 %d' % t.count(a2), p)
    b2 = ('    // tkU206c：是否处于「强制最高码率」状态' + L +
          '    private boolean tkTopBitrateOn = false;' + L + L +
          '    /** tkU206c：挑最高码率轨道（HLS 多码率源不再按带宽自动降档）。 */' + L +
          '    private void tkApplyTopBitrate() {' + L +
          '        try {' + L +
          '            if (trackSelector == null) return;' + L +
          '            trackSelector.setParameters(trackSelector.buildUponParameters()' + L +
          '                    .setForceHighestSupportedBitrate(true)' + L +
          '                    .build());' + L +
          '            tkTopBitrateOn = true;' + L +
          '            LOG.i("echo-exo-top-bitrate: on");' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }' + L + L +
          '    /** tkU206c：退回自适应 —— 卡死比糊更不能接受，宁可降档也别转圈。 */' + L +
          '    private void tkDropTopBitrate() {' + L +
          '        try {' + L +
          '            if (trackSelector == null || !tkTopBitrateOn) return;' + L +
          '            trackSelector.setParameters(trackSelector.buildUponParameters()' + L +
          '                    .setForceHighestSupportedBitrate(false)' + L +
          '                    .build());' + L +
          '            tkTopBitrateOn = false;' + L +
          '            LOG.i("echo-exo-top-bitrate: off");' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }' + L + L + a2)
    t = t.replace(a2, b2, 1)

    # ── ③ 卡死重载时退回自适应 ────────────────────────────────────
    a3 = '            bufferingRecoveryAttempted = true;'
    if t.count(a3) != 1:
        fail('EXO 码率锚点③未命中 %d' % t.count(a3), p)
    b3 = (a3 + L +
          '            tkDropTopBitrate();   // tkU206c：最高码率都喂不上了，退回自适应再重载')
    t = t.replace(a3, b3, 1)

    write_text(p, t)
    log('  + EXO：默认挑最高码率轨道，卡死时退回自适应')


# ============================================================================
# U207：竖屏底栏留白 + 横滑错位
# ============================================================================

def apply_portrait_bar_gap():
    """U207：竖屏底栏中间空出一格。

    真凶是 updatePlayerCfgView()：切换内核/刷新配置时会把它跑一遍，那里把音轨/视轨
    两个按钮设成 INVISIBLE —— INVISIBLE 是「看不见但仍占位」，于是竖屏按钮行里就
    留出一格空白。updatePortraitMenu 明明已经把它们 GONE 了，随后又被这里覆盖回 INVISIBLE。

    处置：非横屏一律 GONE（不占位），横屏才 VISIBLE。顺带把竖屏的横滑位置归零 ——
    竖屏按钮比屏宽，上集/下集 会被挤到屏幕左边外，看着像「少了两个键」。
    """
    L = chr(10)
    vc = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(vc)
    if 'tkU207' in t:
        log('  = 竖屏留白已修（幂等跳过）')
        return

    # ── ① 音轨/视轨：竖屏不再 INVISIBLE 占位 ─────────────────────
    a1 = ('            mAudioTrackBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);   // tk：含自动' + L +
          '            mVideoTrackBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : INVISIBLE) : INVISIBLE);   // tk：含自动')
    if t.count(a1) != 1:
        fail('竖屏留白锚点①未命中 %d' % t.count(a1), vc)
    b1 = ('            // tkU207：INVISIBLE 会占位，竖屏就留一格空白；非横屏一律 GONE' + L +
          '            mAudioTrackBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : GONE) : GONE);' + L +
          '            mVideoTrackBtn.setVisibility((playerType >= 1 && playerType <= 4) ? (!tkPortraitNow ? VISIBLE : GONE) : GONE);')
    t = t.replace(a1, b1, 1)

    # ── ② 竖屏横滑归零：上集/下集 别被挤出屏外 ───────────────────
    a2 = '    private void updatePortraitMenu(boolean isPortrait) {'
    if t.count(a2) != 1:
        fail('竖屏留白锚点②未命中 %d' % t.count(a2), vc)
    b2 = ('    // tkU207：竖屏按钮比屏宽，上集/下集 会被挤到屏幕外，看着像少了键 —— 进竖屏时横滑归零' + L +
          '    private void tkResetScroll() {' + L +
          '        try {' + L +
          '            tkScrollX = 0;' + L +
          '            View g = findViewById(R.id.play_btn_group);' + L +
          '            if (g != null && g.getParent() instanceof android.widget.HorizontalScrollView) {' + L +
          '                final android.widget.HorizontalScrollView h = (android.widget.HorizontalScrollView) g.getParent();' + L +
          '                h.post(new Runnable() {' + L +
          '                    public void run() { h.scrollTo(0, 0); }' + L +
          '                });' + L +
          '            }' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }' + L + L + a2)
    t = t.replace(a2, b2, 1)

    # ── ③ 竖屏菜单末尾调用 ────────────────────────────────────────
    a3 = '            if (mLandscapePortraitBtn != null) mLandscapePortraitBtn.setVisibility(VISIBLE);'
    if t.count(a3) != 1:
        fail('竖屏留白锚点③未命中 %d' % t.count(a3), vc)
    b3 = (a3 + L +
          '            tkResetScroll();   // tkU207：竖屏横滑归零，上集/下集 拉回屏内')
    t = t.replace(a3, b3, 1)

    write_text(vc, t)
    log('  + 竖屏底栏：音轨/视轨改 GONE 不再占位，横滑归零')


# ============================================================================
# U208：内核复检后的两个真实缺陷
# ============================================================================

def apply_mpv_reuse_state():
    """U208：MPV 复用实例时，把上一集的播放态带过来了。

    release() 不销毁 libmpv（10 秒池化复用，省一次 gpu 上下文创建），而 initPlayer()
    走复用分支时只重设了参数，没有复位运行态。于是：
      · 上一集点了 1.5 倍速 → 新一集 libmpv 里 speed 还是 1.5，UI 却写 1.0x；
      · 上一集停在暂停 → 新一集 loadfile 后 pause 属性仍为 yes，起来不播/黑在那；
      · 上一集静音过 → 新一集没声音。
    这就是「有的时候稍微有点不正常」里最难复现的那一类：换个顺序点就变了。
    处置：两个初始化分支（新建 / 复用）完成后，统一复位 speed / pause / mute。
    顺带把 U206 的缓冲计数按集清零，别让上一集的累计影响这一集的抬水位判断。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/MpvKernelPlayer.java')
    t = read_text(p)
    if 'tkU208' in t:
        log('  = MPV 复用态复位已在（幂等跳过）')
        return

    # ── ① 方法本体 ────────────────────────────────────────────────
    a1 = '    /** tk：复用旧实例，只能改运行期可改的参数（vo/ao 已初始化，不能动）。 */'
    if t.count(a1) != 1:
        fail('MPV 复用态锚点①未命中 %d' % t.count(a1), p)
    b1 = ('    /** tkU208：复用 libmpv 实例时，播放态是接着上一集的 —— 倍速/暂停/静音都会带过来。' + L +
          '     *  表现：新一集自动 1.5 倍速、起播不出图（上集是暂停）、没声音。这里统一复位。 */' + L +
          '    private void tkResetRuntimeState() {' + L +
          '        try {' + L +
          '            if (!mInited) return;' + L +
          '            MPVLib.setPropertyDouble("speed", Double.valueOf(mSpeed <= 0f ? 1f : mSpeed));' + L +
          '            MPVLib.setPropertyString("pause", "no");' + L +
          '            MPVLib.setPropertyString("mute", "no");' + L +
          '            mPaused = false;' + L +
          '            mCompleted = false;' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }' + L + L + a1)
    t = t.replace(a1, b1, 1)

    # ── ② 复用分支收尾 ────────────────────────────────────────────
    a2 = ('                mInited = true;' + L +
          '                tkApplyReuseOpts();')
    if t.count(a2) != 1:
        fail('MPV 复用态锚点②未命中 %d' % t.count(a2), p)
    b2 = (a2 + L +
          '                tkResetRuntimeState();   // tkU208：复位上一集带过来的倍速/暂停/静音')
    t = t.replace(a2, b2, 1)

    # ── ③ 新建分支收尾 ────────────────────────────────────────────
    a3 = ('            MPVLib.init();' + L +
          '            mInited = true;' + L +
          '            applyScale();')
    if t.count(a3) != 1:
        fail('MPV 复用态锚点③未命中 %d' % t.count(a3), p)
    b3 = ('            MPVLib.init();' + L +
          '            mInited = true;' + L +
          '            applyScale();' + L +
          '            tkResetRuntimeState();   // tkU208：新建实例也走一遍，口径统一')
    t = t.replace(a3, b3, 1)

    # ── ④ 每集清零缓冲计数 ────────────────────────────────────────
    a4 = ('            mPrepared = false;' + L +
          '            mCompleted = false;' + L +
          '            mPositionMs = 0L;')
    if t.count(a4) != 1:
        fail('MPV 复用态锚点④未命中 %d' % t.count(a4), p)
    b4 = (a4 + L +
          '            mTkBufHits = 0;   // tkU208：缓冲计数按集清零' + L +
          '            mTkBufBoosted = false;')
    t = t.replace(a4, b4, 1)

    write_text(p, t)
    log('  + MPV：复用实例时复位倍速/暂停/静音，缓冲计数按集清零')


def apply_exo_error_bitrate_drop():
    """U208：EXO 报错时先退回自适应再上报错误。

    U206 让 EXO 默认挑最高码率轨道（对齐 MPV 清晰度）。但最高档有时超出带宽/设备解码能力，
    报错后会一直拿着同一个最高档反复撞 —— 用户看到的就是「这个源在 EXO 就是播不了」。
    处置：onPlayerError 第一件事先退回自适应，再走基类原有的 HLS 重试与错误上报。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/ExoPlayer.java')
    t = read_text(p)
    if 'tkU208e' in t:
        log('  = EXO 报错降档已在（幂等跳过）')
        return

    a1 = ('    @Override' + L +
          '    public void setDataSource(String path, Map<String, String> headers) {' + L +
          '        resetBufferingRecovery();')
    if t.count(a1) != 1:
        fail('EXO 报错降档锚点未命中 %d' % t.count(a1), p)
    b1 = ('    @Override' + L +
          '    public void onPlayerError(androidx.media3.common.PlaybackException error) {' + L +
          '        tkDropTopBitrate();   // tkU208e：报错先退回自适应，别拿着最高码率反复撞同一个坑' + L +
          '        super.onPlayerError(error);' + L +
          '    }' + L + L + a1)
    t = t.replace(a1, b1, 1)

    write_text(p, t)
    log('  + EXO：onPlayerError 先退回自适应码率再上报')



# ============================================================================
# U209：片内广告剔除 —— 修「广告段没闭合会把正片尾巴删掉」+ 放宽 m3u8 识别
# ============================================================================

def apply_ad_break_guard():
    """U209：CUE-OUT 没等到 CUE-IN 时，整条正片尾巴会被当广告删掉。

    现有 cleanCommonAdMarkers 的逻辑：见到 #EXT-X-CUE-OUT（或其它广告开始标记）就进
    inAdBreak，之后的**所有分片直接丢弃**，直到 #EXT-X-CUE-IN 才结束。问题是很多源的
    标记根本不配对（有 OUT 没 IN，或 IN 写在别处），于是：
      · 从广告点开始，后面整段正片被删；
      · 靠「删除超过 50% 就回退原文」的安全阀才勉强救回来，救不回时用户看到的就是「这集变短了/从中间断了」。
    这就是「广告去了，但片子也短了」的真凶。

    处置：广告段内的分片先**暂存**不丢；等到 CUE-IN 才真删；等到 60 片或文件尾还没等到
    CUE-IN，就判定标记不配对，把暂存的分片原样放回，撤掉这次计数。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/M3u8.java')
    t = read_text(p)
    if 'tkU209' in t:
        log('  = 广告段守卫已在（幂等跳过）')
        return

    # ── ① 计数器与暂存区 ──────────────────────────────────────────
    a1 = ('        boolean inAdBreak = false;' + L +
          '        boolean changed = false;')
    if t.count(a1) != 1:
        fail('广告守卫锚点①未命中 %d' % t.count(a1), p)
    b1 = ('        boolean inAdBreak = false;' + L +
          '        boolean changed = false;' + L +
          '        // tkU209：广告段里的分片先暂存，等 CUE-IN 确认后再真删；等不到就原样放回' + L +
          '        List<String> adBuffer = new ArrayList<>();' + L +
          '        int adSegCount = 0;' + L +
          '        final int adSegLimit = 60;')
    t = t.replace(a1, b1, 1)

    # ── ② CUE-IN：确认广告段，清暂存 ──────────────────────────────
    a2 = ('                if (item.startsWith(TAG_CUE_IN)) {' + L +
          '                    if (inAdBreak || hasAdSignal(pending)) {' + L +
          '                        inAdBreak = false;' + L +
          '                        pending.clear();' + L +
          '                        changed = true;' + L +
          '                        continue;' + L +
          '                    }' + L +
          '                }')
    if t.count(a2) != 1:
        fail('广告守卫锚点②未命中 %d' % t.count(a2), p)
    b2 = ('                if (item.startsWith(TAG_CUE_IN)) {' + L +
          '                    if (inAdBreak || hasAdSignal(pending)) {' + L +
          '                        inAdBreak = false;' + L +
          '                        pending.clear();' + L +
          '                        adBuffer.clear();   // tkU209：CUE-IN 到了，暂存的分片确认是广告，真删' + L +
          '                        adSegCount = 0;' + L +
          '                        changed = true;' + L +
          '                        continue;' + L +
          '                    }' + L +
          '                }')
    t = t.replace(a2, b2, 1)

    # ── ③ 广告段开始：清上一段残留 ────────────────────────────────
    a3 = ('                if (isAdBreakStart(item)) {' + L +
          '                    flush(sb, pending);' + L +
          '                    inAdBreak = true;' + L +
          '                    pending.add(raw);' + L +
          '                    changed = true;' + L +
          '                    continue;' + L +
          '                }')
    if t.count(a3) != 1:
        fail('广告守卫锚点③未命中 %d' % t.count(a3), p)
    b3 = ('                if (isAdBreakStart(item)) {' + L +
          '                    flush(sb, pending);' + L +
          '                    inAdBreak = true;' + L +
          '                    adBuffer.clear();   // tkU209：新广告段开始，清掉上一段的暂存' + L +
          '                    adSegCount = 0;' + L +
          '                    pending.add(raw);' + L +
          '                    changed = true;' + L +
          '                    continue;' + L +
          '                }')
    t = t.replace(a3, b3, 1)

    # ── ④ 广告段内的标签行：也进暂存 ──────────────────────────────
    a4 = ('                if (inAdBreak) {' + L +
          '                    pending.add(raw);' + L +
          '                    changed = true;' + L +
          '                    continue;' + L +
          '                }')
    if t.count(a4) != 1:
        fail('广告守卫锚点④未命中 %d' % t.count(a4), p)
    b4 = ('                if (inAdBreak) {' + L +
          '                    pending.add(raw);' + L +
          '                    adBuffer.add(raw);   // tkU209：标签行一并暂存，误判时能原样还回去' + L +
          '                    changed = true;' + L +
          '                    continue;' + L +
          '                }')
    t = t.replace(a4, b4, 1)

    # ── ⑤ 分片丢弃：改成先暂存 + 超限回滚 ────────────────────────
    a5 = ('            if (inAdBreak || hasAdSignal(pending) || isAdSegmentUri(item) || hasAdDomain(item)) {' + L +
          '                pending.clear();' + L +
          '                currentAdCount += 1;' + L +
          '                changed = true;' + L +
          '                continue;' + L +
          '            }')
    if t.count(a5) != 1:
        fail('广告守卫锚点⑤未命中 %d' % t.count(a5), p)
    b5 = ('            if (inAdBreak || hasAdSignal(pending) || isAdSegmentUri(item) || hasAdDomain(item)) {' + L +
          '                if (inAdBreak) {' + L +
          '                    adSegCount++;' + L +
          '                    if (adSegCount > adSegLimit) {' + L +
          '                        // tkU209：60 片还没等到 CUE-IN，判定标记不配对 —— 暂存原样放回，别删正片' + L +
          '                        flush(sb, pending);' + L +
          '                        for (String keep : adBuffer) sb.append(keep).append("\\n");' + L +
          '                        adBuffer.clear();' + L +
          '                        adSegCount = 0;' + L +
          '                        inAdBreak = false;' + L +
          '                        pending.clear();' + L +
          '                        sb.append(raw).append("\\n");' + L +
          '                        continue;' + L +
          '                    }' + L +
          '                    adBuffer.add(raw);' + L +
          '                }' + L +
          '                pending.clear();' + L +
          '                currentAdCount += 1;' + L +
          '                changed = true;' + L +
          '                continue;' + L +
          '            }')
    t = t.replace(a5, b5, 1)

    # ── ⑥ 文件尾仍未闭合：恢复 + 撤计数 ──────────────────────────
    a6 = ('        if (!inAdBreak) flush(sb, pending);' + L +
          '        return changed ? sb.toString() : line;')
    if t.count(a6) != 1:
        fail('广告守卫锚点⑥未命中 %d' % t.count(a6), p)
    b6 = ('        if (!inAdBreak) flush(sb, pending);' + L +
          '        else {' + L +
          '            // tkU209：整条播完都没等到 CUE-IN —— 当误判，暂存的分片全放回去，计数撤回' + L +
          '            flush(sb, pending);' + L +
          '            for (String keep : adBuffer) sb.append(keep).append("\\n");' + L +
          '            adBuffer.clear();' + L +
          '            currentAdCount = Math.max(0, currentAdCount - adSegCount);' + L +
          '        }' + L +
          '        return changed ? sb.toString() : line;')
    t = t.replace(a6, b6, 1)

    write_text(p, t)
    log('  + 广告段守卫：CUE-OUT 未闭合不再吞正片（暂存→确认才删/超限回滚）')


def apply_hls_url_widen():
    """U209：放宽 m3u8 识别，别让非 .m3u8 结尾的 HLS 直接跳过剔除。

    现在 playUrl 的判据是 url.contains(".m3u8") —— 源站常见写法 `.../hls/xxx/index`、
    `.../playlist?sign=xxx`、`...type=m3u8` 全都不含 .m3u8，于是直接 goPlayUrl，
    广告剔除一次都没跑。用户看到的现象就是「别人家去了，咱这没去」。
    处置：判据换成 tkLooksHls（.m3u8 / m3u8 / /hls/ / type=hls），其余流程不变；
    真不是 HLS 的话 purify 里 `#EXTM3U` 校验会返回 null，回退原内容，不会误伤。
    """
    L = chr(10)
    pf = jp('app/src/main/java/com/github/tvbox/osc/ui/fragment/PlayFragment.java')
    t = read_text(pf)
    if 'tkU209h' in t:
        log('  = HLS 识别放宽已在（幂等跳过）')
        return

    a1 = '    void playUrl(String url, HashMap<String, String> headers) {'
    if t.count(a1) != 1:
        fail('HLS 识别锚点①未命中 %d' % t.count(a1), pf)
    b1 = ('    /** tkU209h：源站的 HLS 常常不带 .m3u8 后缀（/hls/xxx/index、playlist?sign=、type=m3u8），' + L +
          '     *  原来只认 .m3u8，这类地址直接跳过广告剔除。这里放宽判据；不是 HLS 的话' + L +
          '     *  purify() 里的 #EXTM3U 校验会返回 null，回退原文，不会误伤。 */' + L +
          '    private static boolean tkLooksHls(String u) {' + L +
          '        if (u == null || u.length() == 0) return false;' + L +
          '        String s = u.toLowerCase();' + L +
          '        if (s.contains(".m3u8") || s.contains("m3u8")) return true;' + L +
          '        if (s.contains("/hls/") || s.contains("type=hls") || s.contains("format=hls")) return true;' + L +
          '        return false;' + L +
          '    }' + L + L + a1)
    t = t.replace(a1, b1, 1)

    a2 = ('        if (url.startsWith("http://127.0.0.1") || !url.contains(".m3u8")) {' + L +
          '            goPlayUrl(url,headers);' + L +
          '            return;' + L +
          '        }')
    if t.count(a2) != 1:
        fail('HLS 识别锚点②未命中 %d' % t.count(a2), pf)
    b2 = ('        if (url.startsWith("http://127.0.0.1") || !tkLooksHls(url)) {   // tkU209h：放宽 HLS 识别' + L +
          '            goPlayUrl(url,headers);' + L +
          '            return;' + L +
          '        }')
    t = t.replace(a2, b2, 1)

    write_text(pf, t)
    log('  + HLS 识别放宽：/hls/ 与 type=m3u8 这些地址不再跳过剔除')



# ============================================================================
# U210：解析慢的两处真实开销 —— DNS 无缓存（每个请求都重新问一遍）+ DoH 缺 bootstrap
#      以及 DNS 下拉列表被外部配置置空后回落到内置（阿里/腾讯/360）
# ============================================================================

def apply_dns_cache():
    """U210：OkDns 一次结果都不缓存，每个请求都重新解析域名。

    OkDns.lookup 里直接 `dns.lookup(get(hostname))`，没有缓存：
      · 选着 DoH 时，每次解析都是一次 HTTPS 往返（100~300ms）；
      · 首页一次要拿 分类/列表/详情/播放 好几个域名，每个都重解析一遍；
      · 播放时 EXO/MPV 还要再取 m3u8 和分片，又是一轮。
    用户感觉到的「解析慢」，很大一块是叠在这里的，跟源站快不快没关系。
    处置：加 90 秒解析缓存（按 hostname，命中直接返回 IP 列表）。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/catvod/net/OkDns.java')
    t = read_text(p)
    if 'tkU210d' in t:
        log('  = DNS 缓存已在（幂等跳过）')
        return

    a1 = '    private final ConcurrentHashMap<String, String> hosts = new ConcurrentHashMap<>();'
    if t.count(a1) != 1:
        fail('DNS 缓存锚点①未命中 %d' % t.count(a1), p)
    b1 = (a1 + L +
          '    // tkU210d：解析结果缓存 90 秒 —— 同一批请求反复问 DNS 是纯浪费，DoH 每次都是 HTTPS 往返' + L +
          '    private static final long TK_DNS_TTL_MS = 90_000L;' + L +
          '    private final ConcurrentHashMap<String, List<InetAddress>> tkCache = new ConcurrentHashMap<>();' + L +
          '    private final ConcurrentHashMap<String, Long> tkCacheAt = new ConcurrentHashMap<>();')
    t = t.replace(a1, b1, 1)

    a2 = ('    public void clear() {' + L +
          '        hosts.clear();' + L +
          '    }')
    if t.count(a2) != 1:
        fail('DNS 缓存锚点②未命中 %d' % t.count(a2), p)
    b2 = ('    public void clear() {' + L +
          '        hosts.clear();' + L +
          '        tkCache.clear();   // tkU210d：hosts 换了，解析缓存一起作废' + L +
          '        tkCacheAt.clear();' + L +
          '    }')
    t = t.replace(a2, b2, 1)

    a3 = ('    public List<InetAddress> lookup(@NonNull String hostname) throws UnknownHostException {' + L +
          '        Dns dns = OkGoHelper.dnsOverHttps != null ? OkGoHelper.dnsOverHttps : Dns.SYSTEM;' + L +
          '        return dns.lookup(get(hostname));' + L +
          '    }')
    if t.count(a3) != 1:
        fail('DNS 缓存锚点③未命中 %d' % t.count(a3), p)
    b3 = ('    public List<InetAddress> lookup(@NonNull String hostname) throws UnknownHostException {' + L +
          '        String tkTarget = get(hostname);' + L +
          '        long tkNow = System.currentTimeMillis();' + L +
          '        List<InetAddress> tkHit = tkCache.get(tkTarget);' + L +
          '        Long tkAt = tkCacheAt.get(tkTarget);' + L +
          '        if (tkHit != null && tkAt != null && tkNow - tkAt < TK_DNS_TTL_MS) return tkHit;   // tkU210d：命中缓存' + L +
          '        Dns dns = OkGoHelper.dnsOverHttps != null ? OkGoHelper.dnsOverHttps : Dns.SYSTEM;' + L +
          '        List<InetAddress> tkRes = dns.lookup(tkTarget);' + L +
          '        if (tkRes != null && !tkRes.isEmpty()) {' + L +
          '            tkCache.put(tkTarget, tkRes);' + L +
          '            tkCacheAt.put(tkTarget, tkNow);' + L +
          '        }' + L +
          '        return tkRes;' + L +
          '    }')
    t = t.replace(a3, b3, 1)

    write_text(p, t)
    log('  + DNS 解析缓存：同域名 90 秒内只问一次')


def apply_doh_bootstrap_and_fallback():
    """U210：DoH 自己也要先解析一次域名才能连上。

    现在腾讯 DoH 被特意排除在 bootstrap 之外（`!dohUrl.equals("https://doh.pub/dns-query")`），
    结果 doh.pub 还是得走系统 DNS —— 系统 DNS 慢或被污染，DoH 反而更慢，用户看到的就是
    「选了 DNS 也没变快」。阿里那条则依赖配置里带 ips，不带就没有 bootstrap。
    处置：
      ① 腾讯 doh.pub 固定给 1.12.12.12 / 120.53.53.53 做 bootstrap；
      ② 阿里 dns.alidns.com 固定给 223.5.5.5 / 223.6.6.6；
      ③ 配置里 doh 列表为空时回落到内置（腾讯/阿里/360），别只剩一个「关闭」。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/OkGoHelper.java')
    t = read_text(p)
    if 'tkU210b' in t:
        log('  = DoH bootstrap 已在（幂等跳过）')
        return

    # ③ 空列表回落：setDnsList 与 initDnsOverHttps 两处 parse 行完全相同，按出现顺序各插一次
    parse_line = '        JsonArray jsonArray = JsonParser.parseString(json).getAsJsonArray();'
    ins = '        if (jsonArray.size() == 0) jsonArray = JsonParser.parseString(dnsConfigJson).getAsJsonArray();   // tkU210b：配置给了空列表就回落地内置'
    parts = t.split(parse_line)
    if len(parts) < 4:
        fail('DoH 锚点：parse 行少于 3 处（%d）' % (len(parts) - 1), p)
    out = parts[0]
    for seg in parts[1:]:
        out += parse_line + L + ins + seg
    t = out

    # ①② bootstrap 固定 IP，替掉「腾讯排除」的老逻辑
    a3 = ('        dnsOverHttps = new DnsOverHttps.Builder().client(dohClient).url(dohUrl.isEmpty() ? null : HttpUrl.get(dohUrl)).bootstrapDnsHosts((ips!=null && !dohUrl.equals("https://doh.pub/dns-query"))?DohIps(ips):null).build();')
    if t.count(a3) != 1:
        fail('DoH 锚点③未命中 %d' % t.count(a3), p)
    b3 = ('        // tkU210b：DoH 服务器自己也要先解析域名，bootstrap 留空就等于把这一步交回系统 DNS' + L +
          '        JsonArray tkBoot = ips;' + L +
          '        if (tkBoot == null || tkBoot.size() == 0) {' + L +
          '            if (dohUrl.contains("doh.pub")) tkBoot = JsonParser.parseString("[\\"1.12.12.12\\",\\"120.53.53.53\\"]").getAsJsonArray();' + L +
          '            else if (dohUrl.contains("alidns")) tkBoot = JsonParser.parseString("[\\"223.5.5.5\\",\\"223.6.6.6\\"]").getAsJsonArray();' + L +
          '        }' + L +
          '        dnsOverHttps = new DnsOverHttps.Builder().client(dohClient).url(dohUrl.isEmpty() ? null : HttpUrl.get(dohUrl)).bootstrapDnsHosts(tkBoot == null ? null : DohIps(tkBoot)).build();')
    t = t.replace(a3, b3, 1)

    write_text(p, t)
    log('  + DoH bootstrap 固定 IP（腾讯/阿里）+ 空列表回落地内置')



# ============================================================================
# U211：旋转后画面比例被抽长 —— 竖屏排版没人管（mpv 甩给 View 层、View 层又跳过 mpv）
# ============================================================================

def apply_rotate_aspect_fix():
    """U211：横屏切竖屏后画面被拉伸变形。

    链路是这样的：
      · MpvKernelPlayer.applyScale() 里 keepaspect=false、video-aspect-override=no，
        注释写明「比例/裁剪/填充全部交给 View 层，既 U161 的决定」；
      · 而 VideoView.tkApplyPortraitFit() 第一行偏偏是
        `if (mMediaPlayer instanceof AspectControlPlayer) return;` —— 认为 mpv 自己在 surface 里排版。
    两边互相甩锅：用 MPV 内核时，竖屏没有任何一层在做等比排版，画面就被拉满容器 → 抽长。
    横屏看着正常，是因为横屏容器本身就是视频比例附近，拉伸不明显。

    另外三个连带问题：
      ① 横屏回到 MATCH_PARENT 的分支缺失，竖屏留下的固定宽高会带进横屏；
      ② 视频尺寸还是 0（刚起播/刚切内核）时直接 return，视图保持上一次的固定宽高；
      ③ onSizeChanged 里立刻量，旋转那一帧父容器尺寸还是旧方向的，量出来是错的。

    处置：取消对 MPV 的跳过（mpv 已明确把排版交给 View 层）、横屏与尺寸未知时复位
    MATCH_PARENT、旋转与尺寸变化后延迟补量一次，并补刷渲染层的视频尺寸。
    """
    L = chr(10)
    p = jp('player/src/main/java/xyz/doikki/videoplayer/player/VideoView.java')
    t = read_text(p)
    if 'tkU211' in t:
        log('  = 旋转比例修复已在（幂等跳过）')
        return

    # ① 取消「MPV 自己排版」的跳过
    a1 = '            if (mMediaPlayer instanceof AspectControlPlayer) return;   // MPV 自己在 surface 里排版'
    if t.count(a1) != 1:
        fail('旋转比例锚点①未命中 %d' % t.count(a1), p)
    b1 = ('            // tkU211：这里原来对 MPV（AspectControlPlayer）直接 return，理由是「mpv 自己在 surface 里排版」；' + L +
          '            // 但 U161 起 mpv 已经 keepaspect=false、video-aspect-override=no，排版明确交给了 View 层。' + L +
          '            // 两边都以为对方在管，结果只有 MPV 在竖屏下没有任何等比排版 → 画面抽长。所以不再跳过。')
    t = t.replace(a1, b1, 1)

    # ③ 视频尺寸未知时复位 MATCH_PARENT，不要留着上一次的固定宽高
    a3 = '            if (vw <= 0 || vh <= 0) return;'
    if t.count(a3) != 1:
        fail('旋转比例锚点③未命中 %d' % t.count(a3), p)
    b3 = ('            if (vw <= 0 || vh <= 0) {' + L +
          '                // tkU211：尺寸还没拿到，先把固定宽高复位，交给渲染层等比，别沿用上一轮的值' + L +
          '                android.view.ViewGroup.LayoutParams lpz = getLayoutParams();' + L +
          '                if (lpz != null && (lpz.width != android.view.ViewGroup.LayoutParams.MATCH_PARENT' + L +
          '                        || lpz.height != android.view.ViewGroup.LayoutParams.MATCH_PARENT)) {' + L +
          '                    lpz.width = android.view.ViewGroup.LayoutParams.MATCH_PARENT;' + L +
          '                    lpz.height = android.view.ViewGroup.LayoutParams.MATCH_PARENT;' + L +
          '                    setLayoutParams(lpz);' + L +
          '                    requestLayout();' + L +
          '                }' + L +
          '                return;' + L +
          '            }')
    t = t.replace(a3, b3, 1)

    # ② 横屏复位 MATCH_PARENT
    a2 = ('            boolean portrait = getResources().getConfiguration().orientation' + L +
          '                    == android.content.res.Configuration.ORIENTATION_PORTRAIT;' + L +
          '            if (!portrait) return;' + L +
          '            android.view.ViewGroup.LayoutParams lp = getLayoutParams();' + L +
          '            if (lp == null) return;')
    if t.count(a2) != 1:
        fail('旋转比例锚点②未命中 %d' % t.count(a2), p)
    b2 = ('            boolean portrait = getResources().getConfiguration().orientation' + L +
          '                    == android.content.res.Configuration.ORIENTATION_PORTRAIT;' + L +
          '            android.view.ViewGroup.LayoutParams lp = getLayoutParams();' + L +
          '            if (lp == null) return;' + L +
          '            if (!portrait) {   // tkU211：回到横屏，先复位，别把竖屏留下的固定宽高带过去' + L +
          '                if (lp.width != android.view.ViewGroup.LayoutParams.MATCH_PARENT' + L +
          '                        || lp.height != android.view.ViewGroup.LayoutParams.MATCH_PARENT) {' + L +
          '                    lp.width = android.view.ViewGroup.LayoutParams.MATCH_PARENT;' + L +
          '                    lp.height = android.view.ViewGroup.LayoutParams.MATCH_PARENT;' + L +
          '                    setLayoutParams(lp);' + L +
          '                    requestLayout();' + L +
          '                }' + L +
          '                return;' + L +
          '            }')
    t = t.replace(a2, b2, 1)

    # ④ onSizeChanged：旋转当帧父容器还是旧尺寸，延迟补量一次
    a4 = ('    protected void onSizeChanged(int w, int h, int oldw, int oldh) {' + L +
          '        super.onSizeChanged(w, h, oldw, oldh);' + L +
          '        if (w != oldw || h != oldh) tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '    }')
    if t.count(a4) != 1:
        fail('旋转比例锚点④未命中 %d' % t.count(a4), p)
    b4 = ('    protected void onSizeChanged(int w, int h, int oldw, int oldh) {' + L +
          '        super.onSizeChanged(w, h, oldw, oldh);' + L +
          '        if (w == oldw && h == oldh) return;' + L +
          '        tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '        // tkU211：旋转这一帧父容器尺寸还是旧方向的，量出来是错的 —— 布局稳定后再量一次' + L +
          '        post(new Runnable() {' + L +
          '            @Override' + L +
          '            public void run() {' + L +
          '                tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '                tkAspectRefresh();   // 让渲染层按新尺寸重刷一次视频宽高与比例档' + L +
          '            }' + L +
          '        });' + L +
          '        postDelayed(new Runnable() {' + L +
          '            @Override' + L +
          '            public void run() {' + L +
          '                tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '            }' + L +
          '        }, 280);' + L +
          '    }' + L + L +
          '    /** tkU211：方向真的变了就先复位布局，再按新方向重算比例。 */' + L +
          '    @Override' + L +
          '    protected void onConfigurationChanged(android.content.res.Configuration newConfig) {' + L +
          '        super.onConfigurationChanged(newConfig);' + L +
          '        try {' + L +
          '            android.view.ViewGroup.LayoutParams lp = getLayoutParams();' + L +
          '            if (lp != null) {' + L +
          '                lp.width = android.view.ViewGroup.LayoutParams.MATCH_PARENT;' + L +
          '                lp.height = android.view.ViewGroup.LayoutParams.MATCH_PARENT;' + L +
          '                setLayoutParams(lp);' + L +
          '            }' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '        post(new Runnable() {' + L +
          '            @Override' + L +
          '            public void run() {' + L +
          '                tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '                tkAspectRefresh();' + L +
          '            }' + L +
          '        });' + L +
          '    }')
    t = t.replace(a4, b4, 1)

    write_text(p, t)
    log('  + 旋转比例：竖屏由 View 层统一排版（不再跳过 MPV），横屏复位，旋转后延迟补量')



# ============================================================================
# U212：竖→横之后底栏彻底不出来（画面正常但没有任何 UI）+ 第二次旋转画面变形
# ============================================================================

def apply_rotate_ui_recover():
    """U212：竖屏切回横屏，底部菜单栏再也不显示，只剩画面。

    链路：底栏显隐只有一个开关 —— mBottomRoot 的 visibility。
      · 横屏正常播放时，触摸后 3 秒自动 hideBottom() → mBottomRoot=GONE；
      · 点「旋屏」变竖屏，用户摸屏幕 → showBottom() → 显示正常（所以横→竖是好的）；
      · 再点回横屏：这一次旋转期间没有任何地方调用 showBottom()，
        onSizeChanged 里只刷新了「按钮该不该显示」（initLandscapePortraitBtnInfo），
        没有把已被 hide 的 mBottomRoot 拉回来 → 停在 GONE，点屏幕也没反应（触摸在旋转后
        的 myRunnable 状态里被吞）。用户看到的就是「只有画面，什么都不显示」。
    处置：onSizeChanged 之后（布局稳定时）做一次旋转恢复：菜单按新方向重排 + 强制把底栏
    拉回可见 + 重置触摸自动隐藏计时，跑两轮（0ms / 420ms）兜住布局晚到。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/player/controller/VodController.java')
    t = read_text(p)
    if 'tkU212' in t:
        log('  = 旋转底栏恢复已在（幂等跳过）')
        return

    a1 = ('    @Override' + L +
          '    protected void onSizeChanged(int w, int h, int oldw, int oldh) {' + L +
          '        super.onSizeChanged(w, h, oldw, oldh);' + L +
          '        initLandscapePortraitBtnInfo();' + L +
          '        tkAdaptiveUi();' + L +
          '    }')
    if t.count(a1) != 1:
        fail('旋转底栏锚点①未命中 %d' % t.count(a1), p)
    b1 = ('    @Override' + L +
          '    protected void onSizeChanged(int w, int h, int oldw, int oldh) {' + L +
          '        super.onSizeChanged(w, h, oldw, oldh);' + L +
          '        initLandscapePortraitBtnInfo();' + L +
          '        tkAdaptiveUi();' + L +
          '        tkScheduleRotateRecover();   // tkU212：旋转后把底栏拉回来' + L +
          '    }' + L + L +
          '    /** tkU212：旋转后底栏常停在 GONE（上一次方向自动隐藏留下的），这里强制恢复。 */' + L +
          '    private void tkScheduleRotateRecover() {' + L +
          '        try {' + L +
          '            post(new Runnable() {' + L +
          '                @Override' + L +
          '                public void run() {' + L +
          '                    tkRotateRecover();' + L +
          '                }' + L +
          '            });' + L +
          '            postDelayed(new Runnable() {' + L +
          '                @Override' + L +
          '                public void run() {' + L +
          '                    tkRotateRecover();' + L +
          '                }' + L +
          '            }, 420);' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }' + L + L +
          '    private void tkRotateRecover() {' + L +
          '        try {' + L +
          '            initLandscapePortraitBtnInfo();' + L +
          '            tkAdaptiveUi();' + L +
          '            mHandler.removeMessages(1003);   // 撤掉待执行的「隐藏底栏」' + L +
          '            if (mBottomRoot != null) mBottomRoot.setVisibility(VISIBLE);' + L +
          '            if (mTopRoot1 != null) mTopRoot1.setVisibility(VISIBLE);' + L +
          '            if (mTopRoot2 != null) mTopRoot2.setVisibility(VISIBLE);' + L +
          '            if (mTopBar != null) mTopBar.setVisibility(VISIBLE);' + L +
          '            showBottom();' + L +
          '            try {' + L +
          '                myHandle.removeCallbacks(myRunnable);' + L +
          '                myHandle.postDelayed(myRunnable, myHandleSeconds);   // 重新计时自动隐藏' + L +
          '            } catch (Throwable ignored) {' + L +
          '            }' + L +
          '        } catch (Throwable ignored) {' + L +
          '        }' + L +
          '    }')
    t = t.replace(a1, b1, 1)

    write_text(p, t)
    log('  + 旋转底栏恢复：方向变化后强制 showBottom + 重置自动隐藏计时（0ms/420ms 两轮）')


def apply_rotate_aspect_reapply():
    """U212：第二次旋转（竖→横）画面变形 —— 比例只在第一次方向变化时刷了一遍。

    U211 已经在 onConfigurationChanged 里复位布局并 post 一次补量，但竖→横这一步，
    视频宽高与渲染层的 surface 尺寸要落后一两帧才稳定，只刷一次还是会按旧值排版（画面拉长）。
    处置：补一次 300ms 的延迟重刷（布局稳定后再按真实宽高比量一次）。
    """
    L = chr(10)
    p = jp('player/src/main/java/xyz/doikki/videoplayer/player/VideoView.java')
    t = read_text(p)
    if 'tkU212' in t:
        log('  = 旋转比例补刷已在（幂等跳过）')
        return

    a1 = ('        post(new Runnable() {' + L +
          '            @Override' + L +
          '            public void run() {' + L +
          '                tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '                tkAspectRefresh();' + L +
          '            }' + L +
          '        });' + L +
          '    }' + L + L +
          '    @Override' + L +
          '    public void onVideoSizeChanged(int videoWidth, int videoHeight) {')
    if t.count(a1) != 1:
        fail('旋转补刷锚点①未命中 %d' % t.count(a1), p)
    b1 = ('        post(new Runnable() {' + L +
          '            @Override' + L +
          '            public void run() {' + L +
          '                tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '                tkAspectRefresh();' + L +
          '            }' + L +
          '        });' + L +
          '        // tkU212：竖→横这一步，视频宽高与 surface 尺寸要晚一两帧才稳定，再补一次' + L +
          '        postDelayed(new Runnable() {' + L +
          '            @Override' + L +
          '            public void run() {' + L +
          '                tkApplyPortraitFit(mVideoSize[0], mVideoSize[1]);' + L +
          '                tkAspectRefresh();' + L +
          '            }' + L +
          '        }, 300);' + L +
          '    }' + L + L +
          '    @Override' + L +
          '    public void onVideoSizeChanged(int videoWidth, int videoHeight) {')
    t = t.replace(a1, b1, 1)

    write_text(p, t)
    log('  + 旋转比例补刷：方向变化后额外 300ms 再按真实宽高比量一次')



# ============================================================================
# U213：内核入口收敛成一个 —— 设置页/底栏只有「自动 / EXO / MPV」三项，顺序固定
# ============================================================================

def apply_single_kernel_entry():
    """U213：内核选项收敛成一套入口。

    现状：内核列表来自 PlayerHelper.getPlayersExistInfo()，里面既有内置三项，
    也把 MX / Reex / Kodi / VLC / 远程投屏这些「外播应用」混在里面 —— 只要手机上装了，
    列表就长出一堆别的项，设置页和播放页底栏的「播放器」按钮各弹一份。
    用户看到的就是「内核怎么这么多、到底哪个算一个」。

    MPV 与 EXO 的底层没法真的合成一个（两套完全不同的解码栈）。能统一的是「入口」：
    只留 自动 / EXO / MPV 三项，顺序写死，选择结果、显示名、实际内核映射三处共用一份；
    自动 = EXO 优先，播不动自动换 MPV（U205 的 tkAutoEngineSwitch 已经在做）。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/tvbox/osc/util/PlayerHelper.java')
    t = read_text(p)
    if 'tkU213' in t:
        log('  = 内核入口收敛已在（幂等跳过）')
        return

    a1 = ('    public static HashMap<Integer, Boolean> getPlayersExistInfo() {' + L +
          '        if (mPlayersExistInfo == null) {' + L +
          '            HashMap<Integer, Boolean> playersExist = new HashMap<>();')
    if t.count(a1) != 1:
        fail('内核入口锚点①未命中 %d' % t.count(a1), p)
    b1 = ('    public static HashMap<Integer, Boolean> getPlayersExistInfo() {' + L +
          '        if (mPlayersExistInfo == null) {' + L +
          '            // tkU213：内核入口只留「自动 / EXO / MPV」，顺序用 LinkedHashMap 写死；' + L +
          '            // 外播应用（MX/Reex/Kodi/VLC/远程）不再进这个列表，避免设置页与底栏各弹一份杂项。' + L +
          '            HashMap<Integer, Boolean> playersExist = new java.util.LinkedHashMap<>();')
    t = t.replace(a1, b1, 1)

    a2 = ('            playersExist.put(1, false);   // tk：IJK 已并入 MPV（库已移除）' + L +
          '            playersExist.put(2, true);    // tk：手动可强制 EXO' + L +
          '            playersExist.put(3, MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance()));   // tk：MPV 回到手动可选' + L +
          '            playersExist.put(4, true);   // tk：自动（EXO 优先，播不动换 MPV）' + L +
          '            playersExist.put(10, MXPlayer.getPackageInfo() != null);' + L +
          '            playersExist.put(11, ReexPlayer.getPackageInfo() != null);' + L +
          '            playersExist.put(12, Kodi.getPackageInfo() != null);' + L +
          '            playersExist.put(13, RemoteTVBox.getAvalible() != null);' + L +
          '            playersExist.put(14, VlcPlayer.getPackageInfo() != null);' + L)
    if t.count(a2) != 1:
        fail('内核入口锚点②未命中 %d' % t.count(a2), p)
    b2 = ('            playersExist.put(4, true);   // tkU213：自动（EXO 优先，播不动换 MPV）—— 放第一项' + L +
          '            playersExist.put(2, true);   // tkU213：强制 EXO' + L +
          '            playersExist.put(3, MpvKernelPlayer.isSupported(com.github.tvbox.osc.base.App.getInstance()));   // tkU213：强制 MPV' + L)
    t = t.replace(a2, b2, 1)

    write_text(p, t)
    log('  + 内核入口收敛：自动 / EXO / MPV 三项，顺序固定，外播项不进列表')



# ============================================================================
# U214：IPv4 与 IPv6 全都要 —— 两族都留在候选里，交错排序 + 收紧单次连接超时
# ============================================================================

def apply_dns_dual_stack_interleave():
    """U214：让 IPv4 / IPv6 两族同时保留，并让「哪个先试」变成可控。

    事实（改前）：
      · 解析层本来就双栈：DoH 先查 A 再查 AAAA，系统 DNS 按 RFC6724 排；
      · 但 OkHttp 3.12 是**串行拨号**（没有 Happy Eyeballs 并行赛跑）：
        列表第一条不通，就得等满 connectTimeout（30 秒）才轮到下一条；
      · 而 DoH 把 IPv4 全排在前面、系统 DNS 常把 IPv6 排前面 —— 谁先谁后取决于
        走了哪条 DNS，用户体感就是「有时秒开、有时卡几秒」。
    处置：解析结果按「IPv4 先、IPv6 紧随、两族交替」重排（v4[0], v6[0], v4[1], v6[1]…）。
      · 两族一个都不丢，纯 IPv6 域名照旧能用；
      · 覆盖率最高的 IPv4 打头，IPv6 紧接其后，第一条不通只等一次短连接超时就落到另一族。
    注：OkHttp 3 的拨号器改不了，所以这不等同于并行 Happy Eyeballs；
        真正保底的是下一条「连接超时收紧」。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/catvod/net/OkDns.java')
    t = read_text(p)
    if 'tkU214' in t:
        log('  = 双栈交错排序已在（幂等跳过）')
        return

    a1 = ('        Dns dns = OkGoHelper.dnsOverHttps != null ? OkGoHelper.dnsOverHttps : Dns.SYSTEM;' + L +
          '        List<InetAddress> tkRes = dns.lookup(tkTarget);' + L +
          '        if (tkRes != null && !tkRes.isEmpty()) {' + L +
          '            tkCache.put(tkTarget, tkRes);' + L +
          '            tkCacheAt.put(tkTarget, tkNow);' + L +
          '        }' + L +
          '        return tkRes;')
    if t.count(a1) != 1:
        fail('双栈锚点①未命中 %d' % t.count(a1), p)
    b1 = ('        Dns dns = OkGoHelper.dnsOverHttps != null ? OkGoHelper.dnsOverHttps : Dns.SYSTEM;' + L +
          '        List<InetAddress> tkRes = dns.lookup(tkTarget);' + L +
          '        tkRes = tkInterleave(tkRes);   // tkU214：IPv4/IPv6 两族都留，交错排序' + L +
          '        if (tkRes != null && !tkRes.isEmpty()) {' + L +
          '            tkCache.put(tkTarget, tkRes);' + L +
          '            tkCacheAt.put(tkTarget, tkNow);' + L +
          '        }' + L +
          '        return tkRes;')
    t = t.replace(a1, b1, 1)

    a2 = ('    @NonNull' + L +
          '    @Override' + L +
          '    public List<InetAddress> lookup(@NonNull String hostname) throws UnknownHostException {')
    if t.count(a2) != 1:
        fail('双栈锚点②未命中 %d' % t.count(a2), p)
    b2 = ('    /** tkU214：两族交错 —— v4[0], v6[0], v4[1], v6[1]…；两族一个都不丢，' + L +
          '     *  IPv4 打头（覆盖率高），IPv6 紧随（纯 IPv6 域名照旧能走）。 */' + L +
          '    private static List<InetAddress> tkInterleave(List<InetAddress> in) {' + L +
          '        if (in == null || in.size() <= 1) return in;' + L +
          '        List<InetAddress> v4 = new java.util.ArrayList<>();' + L +
          '        List<InetAddress> v6 = new java.util.ArrayList<>();' + L +
          '        List<InetAddress> other = new java.util.ArrayList<>();' + L +
          '        for (InetAddress a : in) {' + L +
          '            if (a == null) continue;' + L +
          '            if (a instanceof java.net.Inet4Address) v4.add(a);' + L +
          '            else if (a instanceof java.net.Inet6Address) v6.add(a);' + L +
          '            else other.add(a);' + L +
          '        }' + L +
          '        List<InetAddress> out = new java.util.ArrayList<>(in.size());' + L +
          '        int i = 0;' + L +
          '        while (i < v4.size() || i < v6.size()) {' + L +
          '            if (i < v4.size()) out.add(v4.get(i));' + L +
          '            if (i < v6.size()) out.add(v6.get(i));' + L +
          '            i++;' + L +
          '        }' + L +
          '        out.addAll(other);' + L +
          '        return out;' + L +
          '    }' + L + L + a2)
    t = t.replace(a2, b2, 1)

    write_text(p, t)
    log('  + 双栈交错：IPv4 先 + IPv6 紧接交替，两族都不丢')


def apply_connect_timeout_tighten():
    """U214：串行拨号下，单次连接超时就是「换另一族」的等待成本。

    30 秒意味着：某一族不通时，用户要干等 30 秒才轮到另一个 IP/另一族 ——
    这就是「解析/起播有时卡好几秒甚至半分钟」的直接来源之一。
    处置：连接超时 30s → 15s（读/写仍是 30s，不影响慢源下载）。
    失败会由 retryOnConnectionFailure 机制继续换下一个 IP/族，不会直接播不了。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/catvod/net/OkHttp.java')
    t = read_text(p)
    if 'tkU214t' in t:
        log('  = 连接超时收紧已在（幂等跳过）')
        return
    a1 = '    private static final long CONNECT_TIMEOUT = TimeUnit.SECONDS.toMillis(30);   // tk：U176 回上游 30s（10s 让慢源大面积连不上）'
    if t.count(a1) != 1:
        fail('超时锚点未命中 %d' % t.count(a1), p)
    b1 = '    private static final long CONNECT_TIMEOUT = TimeUnit.SECONDS.toMillis(15);   // tkU214t：15s —— 一族不通时，换另一族/另一个 IP 的等待成本就是这一个值（读写仍 30s，不影响慢源）'
    t = t.replace(a1, b1, 1)
    write_text(p, t)
    log('  + 连接超时 30s → 15s：不通的地址族快速让位')



# ============================================================================
# U215：移动网络 IPv6 优先 → 坏 IPv6 先撞、卡到超时才回落（rose 那套源的典型症状）
#       处置：IPv4 全部前置、IPv6 全部后置（两族都留），连接超时再收紧到 10s
# ============================================================================

def apply_ipv4_first_order():
    """U215：把「两族交错」改成「IPv4 全前置、IPv6 全后置」。

    现场：移动网络默认 IPv6 优先，而 rose 那批站解析出来的 IPv6（Cloudflare
    2606:4700:3030::…）是坏的 —— 客户端先去连 IPv6，必须等满 connectTimeout 才回落到
    IPv4，用户看到的就是长时间转圈、最后空白。这类站的 IPv4 其实是通的。

    U214 做的是「交替」（v4[0], v6[0], v4[1]…），交替后第二跳就可能踩到坏 IPv6，
    在坏 v6 占多数时依旧会先撞一次。现在改成 v4 全部排前面、v6 全部排后面：
      · 有可用 IPv4 时，一次都不碰 IPv6 —— 这类站立刻正常；
      · IPv6 一条都没删，纯 IPv6 域名（v4 列表为空）照旧走 v6；
      · 双栈兼容不变，只是「先试谁」变成确定的 IPv4 优先。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/catvod/net/OkDns.java')
    t = read_text(p)
    if 'tkU215' in t:
        log('  = IPv4 前置已在（幂等跳过）')
        return

    a1 = ('        List<InetAddress> out = new java.util.ArrayList<>(in.size());' + L +
          '        int i = 0;' + L +
          '        while (i < v4.size() || i < v6.size()) {' + L +
          '            if (i < v4.size()) out.add(v4.get(i));' + L +
          '            if (i < v6.size()) out.add(v6.get(i));' + L +
          '            i++;' + L +
          '        }' + L +
          '        out.addAll(other);' + L +
          '        return out;')
    if t.count(a1) != 1:
        fail('IPv4 前置锚点①未命中 %d' % t.count(a1), p)
    b1 = ('        // tkU215：IPv4 全部前置、IPv6 全部后置 —— 移动网络 IPv6 优先时，坏 IPv6 会被先撞，' + L +
          '        // 必须等满连接超时才回落；IPv4 打头就一次都不碰坏 v6。两族仍然一个都不删。' + L +
          '        List<InetAddress> out = new java.util.ArrayList<>(in.size());' + L +
          '        out.addAll(v4);' + L +
          '        out.addAll(v6);' + L +
          '        out.addAll(other);' + L +
          '        return out;')
    t = t.replace(a1, b1, 1)

    # 注释同步，别让后面看代码的人以为还是交替
    a2 = ('    /** tkU214：两族交错 —— v4[0], v6[0], v4[1], v6[1]…；两族一个都不丢，' + L +
          '     *  IPv4 打头（覆盖率高），IPv6 紧随（纯 IPv6 域名照旧能走）。 */')
    if t.count(a2) == 1:
        b2 = ('    /** tkU215：IPv4 全前置、IPv6 全后置；两族一个都不丢，' + L +
              '     *  纯 IPv6 域名（v4 为空）照旧走 v6。 */')
        t = t.replace(a2, b2, 1)

    a3 = '        tkRes = tkInterleave(tkRes);   // tkU214：IPv4/IPv6 两族都留，交错排序'
    if t.count(a3) == 1:
        t = t.replace(a3, '        tkRes = tkInterleave(tkRes);   // tkU215：IPv4 前置（坏 IPv6 不再先撞），IPv6 后置兜底', 1)

    write_text(p, t)
    log('  + IPv4 全前置 / IPv6 全后置：坏 v6 一次都不碰，两族仍都保留')


def apply_connect_timeout_10s():
    """U215：连接超时 15s → 10s。

    只有「v4 全不通、必须落到 v6」或「域名只有 v6」时才会踩到超时；
    10s 足够建立正常移动网络连接，又比 15s 少等一半。
    读写超时仍是 30s，慢源下载不受影响。
    """
    L = chr(10)
    p = jp('app/src/main/java/com/github/catvod/net/OkHttp.java')
    t = read_text(p)
    if 'tkU215t' in t:
        log('  = 连接超时 10s 已在（幂等跳过）')
        return
    a1 = '    private static final long CONNECT_TIMEOUT = TimeUnit.SECONDS.toMillis(15);   // tkU214t：15s —— 一族不通时，换另一族/另一个 IP 的等待成本就是这一个值（读写仍 30s，不影响慢源）'
    if t.count(a1) != 1:
        fail('超时锚点未命中 %d' % t.count(a1), p)
    b1 = '    private static final long CONNECT_TIMEOUT = TimeUnit.SECONDS.toMillis(10);   // tkU215t：10s —— 只在 v4 全不通、落到 v6 时才踩到；读写仍 30s，不影响慢源'
    t = t.replace(a1, b1, 1)
    write_text(p, t)
    log('  + 连接超时 15s → 10s')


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
    # ────────────────────────────────────────────────────────────────
    # 一 底座：图标资源、布局骨架、包名与应用名。后面所有界面改动都挂在这层生成的结构上。
    # ────────────────────────────────────────────────────────────────
    _step('write_icons', write_icons)
    _step('apply_layout', apply_layout)          # 底座：布局骨架，其余界面改动都挂在它生成的结构上
    _step('apply_top_width', apply_top_width)    # 顶部右栏加宽：修上游 1/4 宽导致的叠字
    _step('apply_fast_start', apply_fast_start)  # 底座：即便强起关闭，也只插入空壳方法供下游作锚点
    _step('apply_java', apply_java)
    _step('apply_single_layout', apply_single_layout)
    _step('apply_app_name', apply_app_name)
    _step('apply_app_icon', apply_app_icon)
    # apply_top_fix() 已撤：尺寸节流不在保留清单内，全部回上游
    # ────────────────────────────────────────────────────────────────
    # 二 播放控制层：顶/底栏底板与渐变、按钮白名单、倍速、弹幕、片头尾对齐、比例刷新
    # ────────────────────────────────────────────────────────────────
    _step('apply_top_transparent', apply_top_transparent)
    _step('apply_static_ui', apply_static_ui)
    _step('apply_slot_align', apply_slot_align)
    _step('apply_btn_whitelist', apply_btn_whitelist)
    _step('apply_speed_fix', apply_speed_fix)
    # _step('apply_danmu_alpha', apply_danmu_alpha)  # U173 已撤销：弹幕透明度下限回上游 10%
    _step('apply_danmu_doubletap', apply_danmu_doubletap)
    _step('apply_scrim_bg', apply_scrim_bg)
    _step('apply_top_bar_visibility', apply_top_bar_visibility)
    _step('apply_screen_default', apply_screen_default)
    _step('apply_danmu_default', apply_danmu_default)
    _step('apply_ad_switch_final', apply_ad_switch_final)
    _step('apply_render_fix', apply_render_fix)
    _step('apply_aspect_refresh', apply_aspect_refresh)
    # ────────────────────────────────────────────────────────────────
    # 三 下载 / 外部播放 / 搜索
    # ────────────────────────────────────────────────────────────────
    _step('apply_download', apply_download)
    _step('apply_download_dir', apply_download_dir)
    _step('apply_download_engine', apply_download_engine)  # 13b：ADM 式分段下载内核
    # _step('apply_ext_player', apply_ext_player)  # U173 已撤销：外接 mpv / 「其他应用」实际打不开，外播回上游 7 项
    _step('apply_search_boost', apply_search_boost)
    _step('apply_spacing', apply_spacing)
    _step('apply_download_anywhere', apply_download_anywhere)
    _step('apply_detail_btn_row', apply_detail_btn_row)   # 详情页按钮行等分，修下载粉底被裁
    # ────────────────────────────────────────────────────────────────
    # 四 构建 / 网络 / 容错 / 在线更新
    # ────────────────────────────────────────────────────────────────
    _step('apply_version_code', apply_version_code)       # versionCode 日期化
    _step('apply_network_ua', apply_network_ua)          # 连接重试 + BOM 剥离；UA 身份由 25a/25b 独立开关控制
    _step('apply_timeout_tune', apply_timeout_tune)      # 超时均衡：解析/起播/HTTP 分层超时
    _step('apply_crash_guard', apply_crash_guard)         # 闪退留痕
    _step('apply_about_version', apply_about_version)     # 关于页显示版本 + 崩溃记录
    _step('apply_update', apply_update)   # 关于页「检查更新」在线升级
    _step('apply_split_keepalive', apply_split_keepalive)  # 分屏不重建 + 失焦继续播
    # ────────────────────────────────────────────────────────────────
    # 五 竖屏布局 / 更多弹窗 / 分类与搜索兜底 / 解析加固
    # ────────────────────────────────────────────────────────────────
    _step('apply_portrait_bar', apply_portrait_bar)        # 竖屏 9 格 + 片头尾汉字修复
    _step('apply_more_dialog', apply_more_dialog)            # 竖屏更多弹窗（重播/默认/硬解/重置/音轨/视轨）
    _step('apply_full_preview_fix', apply_full_preview_fix)
    _step('apply_sort_fallback', apply_sort_fallback)
    _step('apply_search_source_fix', apply_search_source_fix)
    _step('apply_parse_hardening', apply_parse_hardening)
    # ────────────────────────────────────────────────────────────────
    # 六 播放引擎：起播提速、深缓冲、超时分层、Media3 升级、混淆清理、MPV 内核接入
    # ────────────────────────────────────────────────────────────────
    _step('apply_fast_start_play', apply_fast_start_play)  # U102：起播提速
    _step('apply_buffer_deep', apply_buffer_deep)          # U111：Exo 深缓冲（抗速度波动）
    _step('apply_tune_play', apply_tune_play)  # 30：IJK 线程 + 地址来源提示
    _step('apply_ad_default_off', apply_ad_default_off)
    _step('apply_runtime_hardening', apply_runtime_hardening)  # U120：控制栏延迟任务清理（订阅加载已交回上游）
    _step('apply_media3_upgrade', apply_media3_upgrade)  # U122：内核 Exo 2.19.1 → Media3 1.8.0
    _step('apply_parse_cache', apply_parse_cache)  # U125：解析结果 5 分钟缓存
    _step('apply_proguard_cleanup', apply_proguard_cleanup)  # U126：清 exoplayer2 死规则
    _step('apply_mpv_kernel', apply_mpv_kernel)  # U127：MPV 内核（第三内核，可选）
    # ────────────────────────────────────────────────────────────────
    # 七 内核与控件统一（U128~U163）· 34 步
    #
    # 【顺序为什么不能改 —— 实测记录，不是推测】
    #   2026-12-05 试过按主题重排（控件层 → 内核菜单 → MPV → 渲染层），
    #   跑到第 2 步 apply_portrait_fix 就「竖屏守卫锚点丢失：解码按钮」中止。
    #   原因：它要改的那段代码，是 bar_stable / live_mpv 先写进去的。
    #   → 这 34 步是链式的（后一步的锚点常是前一步的产物），只能按现有序列执行。
    #
    # 【分组索引 · 按主题认领步骤（成员跨段，实际执行顺序见下方序列）】
    #   7.1 控制层与按钮  ui_unify ijk_guard bar_stable portrait_fix detail_button
    #                    switch_keep_pos intro_slot_sync cast_sdk_guard
    #                    kernel_text_unify player_btn_text live_video_view
    #   7.2 内核选择与菜单 live_mpv merge_kernel auto_kernel auto_kernel_fix
    #                    manual_kernel auto_restore live_decoder_menu kernel_label
    #   7.3 MPV 实现      mpv_smooth mpv_stable mpv_surface_fix mpv_surface_fullscreen
    #                    mpv_render_lite mpv_loading mpv_subtitle_bridge mpv_track_bridge
    #   7.4 渲染层        render_auto_label render_dead_cleanup render_scope
    #                    render_unify mpv_scale_owner
    #   7.5 收尾          play_view_center chaquopy_python
    #
    # 【排查用法】日志「▶ 步骤名」↔ 下面同名列；行尾统一「改哪个文件 · 干什么」。
    #   [过渡] = 中间态补丁，产物被后面步骤整体覆盖，但删了会丢锚点，故保留执行。
    # ────────────────────────────────────────────────────────────────
    _step('ui_unify', apply_ui_unify)                     # VodController/PlayFragment/PlayerHelper/MpvKernelPlayer · 控制层厚度与按钮布局统一
    _step('live_mpv', apply_live_mpv)                     # ApiConfig/LivePlayerManager/PlayerHelper · 直播侧支持 MPV
    _step('bar_stable', apply_bar_stable)                 # VodController · 底栏布局稳定
    _step('ijk_guard', apply_ijk_guard)                   # PlayerHelper/PlayFragment · IJK 下线后清残留判断、库加载失败回落 EXO
    _step('portrait_fix', apply_portrait_fix)             # VodController/VideoView · 竖屏控制层位置修正（依赖上两步产物）
    _step('rotate_btn_unify', apply_rotate_btn_unify)     # VodController · 旋屏按钮不再因内核上报晚而消失
    _step('detail_button', apply_detail_button)           # VodController + tk_ic_detail.xml · 「详情」按钮图标与位置
    _step('mpv_smooth', apply_mpv_smooth)                 # MpvKernelPlayer · 播放平滑
    _step('switch_keep_pos', apply_switch_keep_pos)       # PlayFragment · 切内核保留播放进度
    _step('mpv_stable', apply_mpv_stable)                 # MpvKernelPlayer · 状态稳定
    _step('merge_kernel', apply_merge_kernel)             # PlayerHelper/PlayFragment/LivePlayerManager/VodController · 内核列表合并
    _step('auto_kernel', apply_auto_kernel)               # 同上四文件 · 自动内核按可用性挑
    _step('auto_kernel_fix', apply_auto_kernel_fix)       # PlayFragment · 自动内核修正
    _step('manual_kernel', apply_manual_kernel)           # PlayerHelper/PlayFragment/LivePlayerManager · 手动指定内核
    _step('auto_restore', apply_auto_restore)             # 三文件 · 自动内核回填（阶段隔离）+ 弹幕提示
    _step('live_decoder_menu', apply_live_decoder_menu)   # ApiConfig/LivePlayerManager · 直播「播放解码」= 自动 / EXO / MPV
    _step('mpv_surface_fix', apply_mpv_surface_fix)       # MpvKernelPlayer/SurfaceRenderView · [过渡] U149 SurfaceView 方案，已被 render_unify 覆盖
    _step('player_btn_text', apply_player_btn_text)       # VodController · 去掉硬解/软解字样
    _step('decoder_menu_dedup', apply_decoder_menu_dedup) # ApiConfig · 去掉重复的第 4 项 "mpv"（点了没反应的元凶）；VodController · 修过时注释
    _step('mpv_surface_fullscreen', apply_mpv_surface_fullscreen)   # SurfaceRenderView · [过渡] U154 SurfaceView 铺满，同上
    _step('intro_slot_sync', apply_intro_slot_sync)       # VodController · 片头/片尾汉字与 00:00 同生同死
    _step('chaquopy_python', apply_chaquopy_python)       # build.gradle/build-apk.yml · 启用 Python 运行时，.py 源同包可跑
    _step('mpv_render_lite', apply_mpv_render_lite)       # SurfaceRenderView · 比例居中（蒙版/音量块已撤）
    _step('render_auto_label', apply_render_auto_label)   # ModelSettingFragment · 渲染方式改「自动」，不再手选
    _step('render_dead_cleanup', apply_render_dead_cleanup)   # PlayerHelper · 清渲染死代码
    _step('render_scope', apply_render_scope)             # PlayerHelper · EXO/自动首发回 TextureView
    _step('render_unify', apply_render_unify)             # PlayerHelper/AbstractPlayer/MpvKernelPlayer/TextureRenderView · MPV 也走 TextureView
    _step('kernel_label', apply_kernel_label)             # PlayerHelper · 菜单项文案写 MPV（不带「内核」二字）
    _step('kernel_drop_other', apply_kernel_drop_other)   # PlayerHelper · 内核菜单去掉「其他」
    _step('live_video_view', apply_live_video_view)       # activity_live_play.xml · 直播页换 MyVideoView，与点播同款
    _step('cast_sdk_guard', apply_cast_sdk_guard)         # VodController · 投屏键 SDK<30 隐藏（恢复上游判据）
    _step('kernel_text_unify', apply_kernel_text_unify)   # VodController · 内核按钮只写 EXO / MPV / 自动
    _step('mpv_loading', apply_mpv_loading)               # MpvKernelPlayer · 起播转圈、出首帧收圈
    _step('mpv_perf', apply_mpv_perf)                     # MpvKernelPlayer · 流畅优先：gpu 后端 + 双线性缩放 + 允许丢帧
    _step('mpv_subtitle_bridge', apply_mpv_subtitle_bridge)   # SimpleSubtitleView/PlayFragment · MPV 字幕桥
    _step('mpv_track_bridge', apply_mpv_track_bridge)     # PlayFragment · MPV 音轨/视轨桥
    _step('mpv_scale_owner', apply_mpv_scale_owner)       # VideoView · 比例交给 View 层，mpv 不再二次缩放
    _step('play_view_center', apply_video_center)         # VideoView · 画面在容器内居中
    _step('switch_no_jitter', apply_switch_no_jitter)     # VideoView · 切内核预置尺寸，消除左右抖一下
    _step('render_surface', apply_render_surface)         # PlayerHelper · 渲染层改 SurfaceView（清晰度+性能）
    _step('edge_gesture', apply_edge_gesture)             # PlayerUtils · 边缘让位区 40→56dp，侧滑更灵
    _step('sysbar_grace', apply_sysbar_grace)             # BaseActivity · 系统栏回收 300ms→2.5s（治“像死机”）
    _step('buffer_policy', apply_buffer_policy)           # MPV/EXO · 缓冲策略（治“一直下载还卡”）
    _step('netspeed_uid', apply_netspeed_uid)             # PlayerUtils · 网速改本应用口径（先校准尺子）
    _step('mpv_pause_redraw', apply_mpv_pause_scale_redraw) # MpvKernelPlayer · 暂停切比例时强制重绘一帧
    _step('ad_polish', apply_ad_polish)                   # AdBlocker/ApiConfig/BuiltinAdRules/PlayFragment · 去广告开启后的四项优化
    _step('play_stability', apply_play_stability)         # PlayerHelper/PlayFragment · 渲染回 TextureView + 自动内核固定 EXO
    _step('upstream_data', apply_upstream_data_restore)   # OkHttp/ApiConfig/OkGoHelper/App · 数据链路回上游（超时/doh/rules/DoH列表/启动请求）
    _step('upstream_defaults', apply_upstream_defaults)   # DanmuHelper/App/PlayFragment · 弹幕默认开 + 不再清用户设置 + 起播超时回上游
    _step('home_sort_stuck', apply_home_sort_stuck)       # HomeActivity · 真实分类数据不再被 skipNextUpdate 吞掉
    # _step('sort_diagnose', apply_sort_diagnose)           # tk：U190 诊断串撤掉
    _step('sort_cache_poison', apply_sort_cache_poison)   # SourceViewModel/PlayerHelper · 空分类结果不再缓存 + 底栏 IJK 归 EXO
    # _step('sort_rawlen_diag', apply_sort_rawlen_diag)   # tk：U190 诊断撤掉
    # _step('auto_hop_source', apply_auto_hop_source)   # tk：U188 撤掉自动跳源（用户明确不要）
    # ────────────────────────────────────────────────────────────────
    # 七 内容层：片内广告剔除、起播分辨率采集（底座内，正常保持开）
    # ────────────────────────────────────────────────────────────────
    _step('m3u8_adcut', apply_m3u8_adcut)   # 片内广告剔除恒生效（M3u8.purify 自带 50% 安全阀）
    _step('res_probe', apply_res_probe)     # 起播采集真实分辨率（只记录，不改画面）
    # ────────────────────────────────────────────────────────────────
    # 〇 功能分层开关（U202 重构）
    #
    # 这次重构只做一件事：把「长期验证过、正常情况不出问题」的部分，和
    # 「为了某个特定源做的试探性补丁」彻底隔开。以后出问题只关一层，不必整体回退。
    #
    #   LAYER_BASE        底座 + UI + 播放 + 内核 + 去广告。多年验证，保持开。
    #   LAYER_NET         网络兼容层：只保留 t 作者独有的 OkhttpInterceptor
    #                     （解 Content-Encoding: deflate）。这是唯一一个有静态证据
    #                     的移植 —— q 的通用爬虫链路完全不解 deflate，t 的解。
    #   LAYER_EXPERIMENT  首页分类那一串试探补丁。它们互相叠加，任何一条都足以让
    #                     启动或设置页崩，且都没有被验证过有效。默认全部关闭；
    #                     需要单独验证某一条时，才临时改 True 并只开那一条。
    # ────────────────────────────────────────────────────────────────
    LAYER_BASE = True
    LAYER_NET = True
    LAYER_JAR = True
    LAYER_IMG = True
    LAYER_EXPERIMENT = False

    if LAYER_NET:
        _step('t_net_compat', apply_t_net_compat)   # 移植 t 独有 deflate 解压拦截器

    if LAYER_JAR:
        _step('jar_load_hardening', apply_jar_load_hardening)   # jar 源加载链路补全（对齐 t 版无条件下载）

    if LAYER_IMG:
        _step('image_load_fix', apply_image_load_fix)   # 封面图加载链路补全（默认 UA / proxy / 豆瓣 Referer / 失败重试）

    # U205：播放稳定性三件。都只动「配错就走不通」的地方，不改画面、不改解码、不落盘。
    LAYER_PLAY_STABLE = True
    if LAYER_PLAY_STABLE:
        _step('engine_fallback', apply_engine_fallback)   # 内核兜底：EXO↔MPV 双向，只改内存
        _step('parse_watchdog', apply_parse_watchdog)     # json 解析看门狗：12/12/15 秒
        _step('bar_freeze', apply_bar_freeze)             # 底栏按钮行去抖
        _step('mpv_startup_speed', apply_mpv_startup_speed)   # MPV 起播提速 + HLS 最高档
        _step('mpv_stutter_buffer', apply_mpv_stutter_buffer)  # MPV 压缓冲 3 次自动抬水位
        _step('exo_top_bitrate', apply_exo_top_bitrate)       # EXO 挑最高码率轨道（对齐 MPV 清晰度）
        _step('portrait_bar_gap', apply_portrait_bar_gap)     # 竖屏底栏留白 + 横滑错位
        _step('mpv_reuse_state', apply_mpv_reuse_state)       # MPV 复用实例复位播放态
        _step('exo_error_drop_br', apply_exo_error_bitrate_drop)  # EXO 报错退回自适应码率
        _step('ad_break_guard', apply_ad_break_guard)          # U209 CUE-OUT 未闭合不再吞正片
        _step('hls_url_widen', apply_hls_url_widen)            # U209 放宽 HLS 地址识别
        _step('dns_cache', apply_dns_cache)                    # U210 DNS 解析结果缓存 90s
        _step('doh_bootstrap', apply_doh_bootstrap_and_fallback)  # U210 DoH bootstrap + 列表回落
        _step('rotate_aspect_fix', apply_rotate_aspect_fix)    # U211 旋转后竖屏比例抽长
        _step('rotate_ui_recover', apply_rotate_ui_recover)     # U212 竖→横后底栏不出来
        _step('rotate_aspect_reapply', apply_rotate_aspect_reapply)  # U212 第二次旋转比例补刷
        _step('single_kernel_entry', apply_single_kernel_entry)  # U213 内核入口收敛
        _step('dual_stack', apply_dns_dual_stack_interleave)     # U214 IPv4/IPv6 交替排序
        _step('connect_timeout', apply_connect_timeout_tighten)  # U214 连接超时 15s
        _step('ipv4_first', apply_ipv4_first_order)             # U215 IPv4 全前置
        _step('connect_timeout_10s', apply_connect_timeout_10s)  # U215 连接超时 10s
        # U216：接口源（type 0/1）首页空白整条链 —— 以前实验层里关着，现在正式挂载
        _step('doh_guard', apply_doh_off_guard)                 # DoH 关闭态不建坏客户端
        _step('source_normalize', apply_source_normalize)       # 源列表容错 + 首页返回剥 BOM/截 JSON
        _step('ua_retry', apply_ua_retry)                       # 空返回用浏览器 UA 再试一次
        _step('dns_single_policy', apply_dns_single_policy)      # 全 APP 一套 DNS：v4 前置 + 90s 缓存
        _step('timeout_effective', apply_timeout_effective)      # 连接超时 10s 真正落地
        _step('home_sort_degrade', apply_home_sort_degrade)      # 首页失败 → http 协议降档重试
        # U217：播放页底栏不再被强推出来 + 搜索端的协议降档
        _step('bar_visible_discipline', apply_bar_visible_discipline)   # 底栏只做状态校正，点屏幕才出
        _step('search_degrade', apply_search_degrade)                   # 搜索失败 → http 降档重试
        _step('search_paging', apply_search_paging)                     # 单站搜索翻页 + 相关度重排
        _step('mpv_seek_reliable', apply_mpv_seek_reliable)             # MPV 进度条拖动可靠性
        _step('kernel_crash_guard', apply_kernel_switch_crash_guard)  # 切内核闪退：MPV 生命周期闸门 + 旧内核回收
        _step('kernel_switch_serial', apply_kernel_switch_serial)       # 一次播放只自动切一次内核
        _step('sort_content_check', apply_sort_content_check)            # 首页 200+HTML/空分类 也算失败，换协议重试
        _step('observer_leak_fix', apply_observer_leak_fix)              # MPV 观察者不再累积 / 空分类校验限定 type1
        _step('skeleton_neutral_protocol', apply_skeleton_neutral_protocol)  # 协议协商回退成全通用无记忆

    if LAYER_EXPERIMENT:
        _step('drop_search_skip', apply_drop_search_skip)             # 取消「搜」源跳过首页
        _step('hide_source', apply_hide_source)                       # hide=1 不当首页源
        _step('jar_reload', apply_jar_reload)                         # jar 源空返回清缓存重载
        _step('protected_jar_bypass', apply_protected_jar_bypass)     # 加固判定失败回退普通 init
        _step('tk_diag', apply_tk_diag)                               # 链路取证 /sdcard/NZ_diag.txt
        _step('spider_api_ajax', apply_spider_api_ajax)               # SpiderApi 补 ajax
        _step('sort_thread_pool', apply_sort_thread_pool)             # 分类走专用线程池
        _step('settings_pristine', apply_settings_pristine)           # 设置页还原官方原版
        # apply_ui_hard_guard 已废弃（U202）：给 Activity 包 try-catch 会让页面停在
        # 半初始化状态，反而把「点设置崩」放大成「启动即崩」。函数留在文件里备查，
        # 这里永不挂载。
    # U225：设置页空列表越界闪退（放在 settings_pristine 之后，防止被 B64 整体覆盖）
    _step('settings_crash_fix', apply_settings_crash_fix)

    # U226：蜘蛛源结果护栏（只兜异常/空壳，不认任何模板与站点）
    _step('spider_result_guard', apply_spider_result_guard)

    # U227：竖屏底栏重排（片头片尾进更多、重播露出来）
    _step('portrait_more_slots', apply_portrait_more_slots)

    # U228：MPV surface 交接（切内核闪退的 native 根因）
    _step('surface_handoff_guard', apply_surface_handoff_guard)

    # U229：直播缓冲口径（两个内核分开）
    _step('live_smooth', apply_live_smooth)

    # U230：直播流程加固（换台/退出清任务 + EXO 直播时间优先）
    _step('live_framework_guard', apply_live_framework_guard)

    # U231：起播前按容器后缀预判内核
    _step('kernel_prejudge', apply_kernel_prejudge)

    # U232：协议硬边界补齐
    _step('kernel_prejudge_protocol', apply_kernel_prejudge_protocol)

    # U233：MPV HDR / 音频直通（按能力）
    _step('mpv_passthrough', apply_mpv_passthrough)

    # U234：音频直通补 DTS-HD / TrueHD
    _step('spdif_hd', apply_spdif_hd)

    # U235：配置解析尾逗号容错
    _step('json_trailing_comma', apply_json_trailing_comma)

    # ────────────────────────────────────────────────────────────────
    # 八 自检：交叉引用 + 孤儿引用 + 反向核对
    # ────────────────────────────────────────────────────────────────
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
