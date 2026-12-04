# 家用直播源自动维护

这个项目每天从 4 份公开 M3U 收集候选线路。按 2026-11-28 下载的版本，初步归并得到 **575 个候选频道名和约 2,001 条不同线路地址**；它们只是候选，只有通过 GitHub 云端动态音视频抽样检查的线路才会写入播放清单。每个频道最多保留 3 条来自不同主机的线路。

输出文件是 `dist/household.m3u`，运行状态见 `dist/status.md`。GitHub Actions 每天北京时间约 13:17 运行，也可手动触发。GitHub 云端测流不能代表家里宽带的实播表现；地址可能按地区或运营商限制，仍需在电视上确认。

## 在 VsTV 中使用

订阅仓库的 Raw 播放列表地址：

```text
https://raw.githubusercontent.com/laofahai/home-tv-playlist/main/dist/household.m3u
```

同一频道的多条线路会以相同频道名连续写入 M3U。VsTV 会将它们合并为该频道的多条线路，当前线路播放失败时可以切换备用线路。其他播放器是否合并同名频道，取决于播放器本身。

## 更新规则

- 每轮检查当前线路和候选线路；检查失败不会覆盖已有的最后可用播放清单。
- 频道当前线路本轮失败时，先保留观察；连续两次日检失败后才移除，避免单次线路抖动造成误删。
- 每个频道最多输出 3 条检查通过且来自不同主机的线路。
- 已有频道的新备用线路单次检查通过即可加入；新频道需连续两天检查通过才加入。
- 检测的是动态视频帧和音轨，不识别画面台标。频道名可能错标，电视端仍需抽查实际内容。
- 播放器会尝试备用线路，但如果频道的所有来源都失效，需等待下一轮自动更新，或手动触发工作流。

GitHub 定时任务可能延迟；公开仓库长期没有活动时，GitHub 也可能停用定时工作流。可在仓库 Actions 页面查看运行状态或手动触发。

## 手动运行

需要本机已安装 FFmpeg 和 Python 3.12 或更新版本。

```sh
python -m unittest discover -s . -p 'test_*.py'
python refresh.py
```

## 参考项目

- [VsTV](https://github.com/vesaaa/vstv) 的说明支持将同名频道合并为多条线路，并在播放失败时切换线路。
- [cs3306/IPTV-Sources](https://github.com/cs3306/IPTV-Sources) 汇总多份公开清单，使用 ffprobe、静态画面过滤，并给同一频道保留备用线路。
- [iptv-org/iptv](https://github.com/iptv-org/iptv) 将收集、更新、格式检查、校验、生成和发布串成每日工作流。
- GitHub 的 [schedule 工作流说明](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows)列出定时延迟和长期不活跃时停用等行为。
