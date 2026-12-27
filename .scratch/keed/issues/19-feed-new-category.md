# 19: feed+ 指定的分类不存在时新建分类

**What to build:** `feed+: <url> [分类]` 里的分类不一定要是现有的 8 类之一：
- 先按现有分类的 id 匹配（不区分大小写），再按名称匹配（忽略空格、不区分大小写）。匹配到了就用这个分类。
- 两个都匹配不上，就新建一个分类，名字就是用户写的文本（URL 之后的整段，可以包含空格）。新分类的 id 规则：名字是 ASCII 时，转成小写、空格换成 `-`，作为 slug；否则用 `c-` 加名字 sha1 的前 6 位。id 不能和已有的 id 重复。
- 新分类保存在机器维护的 `config/categories_extra.txt` 里，每行格式是 `id<TAB>名称  # #<issue>`。加载配置时，把它们追加到 categories 里，排在「综合」(misc) 之前，顺序按文件里的顺序。
- 新分类只靠 keedCategory 收文章，不加关键词规则。
- 撤销：重新打开 feed+ issue 时，除了删掉源，如果这个分类是这个 issue 新建的，并且已经没有别的源固定到它，就把这个分类也删掉。
- 回复评论里写明「新建了分类 X（id）」。

各端的影响：
- 每日列表的 `categories` 字段会带上新分类。推送端、每日网页、源管理页都是从数据里读分类的，不需要改代码，但要确认。
- 源管理页的分类下拉框读的是 sources.json 里的分类列表（新分类也要在里面），并且加一个「新分类…」选项，选它时出现输入框，提交时生成 `feed+: <url> <新分类名>`。
- Kindle 不使用分类，不受影响。

**Blocked by:** 17, 18

**Status:** ready-for-agent（实现在 t/19-category-and-fixes，等编排者合并）

- [x] 匹配规则（id、名称、新建）和 id 生成规则有测试，包括与已有 id 冲突、名称带空格、中文名称三种情况
- [x] categories_extra.txt 的读写，以及加载后的顺序（新分类排在 misc 前面）
- [x] 新分类能收到文章：经 run_daily，固定到新分类的源，其文章的 category 是新 id，day.categories 里也有这个分类
- [x] 撤销时，只删掉没人用的、由这个 issue 新建的分类
- [x] 推送端：带新分类的样本数据能正确渲染（加一条测试）
- [x] 源管理页：下拉框里有新分类，「新分类…」选项生成的 URL 正确（用 node 测）
- [x] spec 和 README 的命令说明都要更新

## Comments

### 2026-12-27 实现者：实现说明（t/19-category-and-fixes）

- 分类匹配和新建在 `crawler/feedcmd.py`（`resolve_category`、`new_category_id`），分类文本是 URL 后面的整段（合并多余空白）。id 规则的补充决定：名称是 ASCII **且只含字母、数字、空格、`-`、`_`** 时才用 slug，否则（例如 `C++ Sec`）也用 `c-` 加 sha1 前 6 位，避免 id 里出现不能放进 HTML id / 文件的字符；id 冲突时加 `-2`、`-3`。分类名不能含 `#`（行尾 `# #<issue>` 要靠它解析）。
- `config/categories_extra.txt` 的读写和合并在 `crawler/config.py`（`read_extra_categories`、`merge_categories`、`extra_line`）；`load_config(path, root=)` 多了 `root` 参数，合并后的列表放在 `cfg["categories"]`，keed.yml 原样的列表留在 `cfg["_yml_categories"]`（feed 命令在拉取最新 main 后重新合并）。
- 新建分类作为一条 `add_category` 效果记进 `config/feed_effects.json`（和票 17 审查修复一起做的效果记录），撤销时没有任何合集里的源固定到它才删；不是这个 issue 新建的分类从不删。
- 推送端、每日网页本来就从数据读分类，没改代码，各加了一条测试确认（`test_pusher.py`、`test_feedcmd.py::test_daily_run_puts_articles_of_feed_pinned_to_new_category_under_it`）。源管理页：sources.json 新增 `categories`，下拉框由同一份列表生成，末尾「新分类…」（值 `__new__`）选中时出现输入框，生成 `feed+: <url> <新分类名>`。

### 2026-12-27 实现者：沙箱真实网络试跑

真实 `fetch.http_get` + 只记录不写入的假 GitHub 客户端（评论、加减标签、关闭都只记在内存里），在仓库 config/ 的临时 git 副本上按顺序跑同一个 issue #9001，标题 `feed+: https://words.filippo.io/ 密码学 研究`：

| 步骤 | 事件 | 结果 |
| --- | --- | --- |
| 1 | opened | ✅ 自动发现 `https://words.filippo.io/rss/`（Filippo Valsorda）；回复「新建了分类 密码学 研究（`c-df67a8`）」，最近 5 篇都分到「密码学 研究」；`categories_extra.txt` 新增 `c-df67a8<TAB>密码学 研究  # #9001`，CustomRSS.opml 新增一行 outline（`keedCategory="c-df67a8" keedIssue="9001"`），`feed_effects.json` 记下 `add_category` + `add_outline` 两条；关闭 |
| 2 | reopened | ↩️ 撤销：删掉 outline 和分类（没有别的源用它），删掉 #9001 的效果记录；加 `undone` 标签、关闭。`git diff` 为空：三个文件和试跑前逐字节一致 |
| 3 | reopened（带 undone） | ✅ 重新执行，结果和步骤 1 完全相同（同样的 id、同样的三处改动）；去掉 `undone` 标签、关闭 |
