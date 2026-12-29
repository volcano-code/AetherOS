# R5-03 公开通过的候选差异

按独立组、第二轮回归和首轮回归分别展示。每题内容相同的提交合并展示，所有公开通过的提交均在内，包括未通过保留样例或上游检查的提交。

这些是评测样例，尚未经过维护者审核。上游检查只覆盖随历史修复变更的测试。请勿直接应用到工作目录。每条摘要按归档格式对原始差异的 JSON 字符串计算，表中展示时去除了行末空白。见[许可索引](LICENSES.md)。

独立组 C 的两种追加路径沿用各自前三轮已公开通过的提交，同题相同差异只展示一次。

## 独立组 C

0 道题有提交，合计 0 份，按同题相同差异合并后展示 0 份。

## 独立组 B

1 道题有提交，合计 1 份，按同题相同差异合并后展示 1 份。

### 独立组 B F04 · mahmoud/boltons · `Stats.get_quantile`

[父版本 b7a534db3d](https://github.com/mahmoud/boltons/tree/b7a534db3d7f92a425693e24c9d2975fec652b56)

Computing a quantile on an empty statistics sample raises an indexing error. For any valid probability return the configured default if the sample is empty. Keep interpolation of populated samples and the error for probabilities outside the unit interval.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 表达式编辑与纠错 | 模型编写 | 保留通过 | 无变更测试 |

差异摘要 `62c3d601451423551088a37976ae66ed1b0d534fd95d7c2ef1debef59c74398f`

```diff
--- a/boltons/statsutils.py
+++ b/boltons/statsutils.py
@@ -395,7 +395,7 @@
         q = float(q)
         if not 0.0 <= q <= 1.0:
             raise ValueError('expected q between 0.0 and 1.0, not %r' % q)
-        return self._get_quantile(self._get_sorted_data(), q)
+        return self._get_quantile(self._get_sorted_data(), q) if self.data else self.default

     def get_zscore(self, value):
         """Get the z-score for *value* in the group. If the standard deviation
```

## 独立组 A

1 道题有提交，合计 2 份，按同题相同差异合并后展示 1 份。

### 独立组 A F10 · mahmoud/boltons · `slugify`

[父版本 48c243ba77](https://github.com/mahmoud/boltons/tree/48c243ba776cba31b21a99111c4f1c3ebbbf264a)

Generating a slug returns an empty string for nonempty text consisting entirely of punctuation or spaces. Keep at least a delimiter for these inputs, leave genuinely empty text empty and respect custom delimiters and case handling.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 模型选取或重写 | 模型编写 | 仅公开通过 | 无变更测试 |
| 初稿后按序尝试 | 模型编写 | 仅公开通过 | 无变更测试 |

差异摘要 `b0cf3fe759106a115fc7cde29bff02c8c13b2da9eb119eab578038764fbf03d3`

```diff
--- a/boltons/strutils.py
+++ b/boltons/strutils.py
@@ -77,7 +77,7 @@
     True

     """
-    ret = delim.join(split_punct_ws(text))
+    ret = delim.join(split_punct_ws(text)) or delim
     if ascii:
         ret = asciify(ret)
     if lower:
```

## 反例纠错主组

9 道题有提交，合计 26 份，按同题相同差异合并后展示 10 份。

### 反例纠错主组 F05 · pypa/packaging · `generic_tags`

[父版本 b097450461](https://github.com/pypa/packaging/tree/b097450461523502ada842f98274449ad74ff1ff)

Asking for generic wheel tags with an explicitly empty platform list unexpectedly returns host platform tags. Honor the supplied iterable even if empty. Only omitted platform selection should use local defaults. Preserve the implicit none ABI.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 缺少依赖 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 缺少依赖 |
| 模型选取或重写 | 模型选取 | 保留通过 | 缺少依赖 |

差异摘要 `08c6f965f610fe746b3bd53e19cc0d4aa6b274e01fa205ff1df829c933c40abf`

```diff
--- a/src/packaging/tags.py
+++ b/src/packaging/tags.py
@@ -555,7 +555,7 @@
         interp_version = interpreter_version(warn=warn)
         interpreter = f"{interp_name}{interp_version}"
     abis = _generic_abi() if abis is None else list(abis)
-    platforms = list(platforms or platform_tags())
+    platforms = list(platforms if platforms is not None else platform_tags())
     if "none" not in abis:
         abis.append("none")
     for abi in abis:
```

### 反例纠错主组 F06 · pallets/click · `_length_hint`

[父版本 79e80fe693](https://github.com/pallets/click/tree/79e80fe69381ca091036e40621775d10029b93f2)

When progress display asks a Python 3 iterator for its length hint, even an ordinary nonnegative integer can trigger NameError. Use valid hints and ignore invalid or missing ones. Objects with a real length should still work.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 模型选取或重写 | 模型编写 | 保留通过 | 修复版失败 |
| 初稿后按序尝试 | 模型编写 | 保留通过 | 修复版失败 |

差异摘要 `eac03f753f0ac2abe572db056a9c727dc8e74807d62d7ca3ef6722bf39becaf6`

```diff
--- a/click/_termui_impl.py
+++ b/click/_termui_impl.py
@@ -40,9 +40,7 @@
             hint = get_hint(obj)
         except TypeError:
             return None
-        if hint is NotImplemented or \
-           not isinstance(hint, (int, long)) or \
-           hint < 0:
+        if hint is NotImplemented or not isinstance(hint, (int, int)) or hint < 0:
             return None
         return hint

```

### 反例纠错主组 F08 · more-itertools/more-itertools · `_windowed_running_max`

[父版本 cb75bb9c55](https://github.com/more-itertools/more-itertools/tree/cb75bb9c55f7ed3e77ce599097e1ba8da411746d)

A moving window maximum is unstable when several values compare equal. It should yield the first maximal item still inside each window. The position of each winning object makes ties observable.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 未通过 |
| 模型选取或重写 | 模型选取 | 保留通过 | 未通过 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 未通过 |

差异摘要 `869fedc74ad49b6eca3ff06a6b7fc7babb01f68d2143b3ab48d6770fbff5b1c9`

```diff
--- a/more_itertools/recipes.py
+++ b/more_itertools/recipes.py
@@ -1516,7 +1516,7 @@
     for index, value in enumerate(iterator):
         if sds and sds[0][0] == index - maxlen:
             sds.popleft()
-        while sds and not sds[-1][1] > value:  # Remove non-decreasing values
+        while sds and sds[-1][1] < value:  # Remove non-decreasing values
             sds.pop()
         sds.append((index, value))  # Most recent value at position -1
         yield sds[0][1]  # Window maximum at position 0
```

### 反例纠错主组 F14 · more-itertools/more-itertools · `exactly_n`

[父版本 f75535b5ed](https://github.com/more-itertools/more-itertools/tree/f75535b5ed95394a3a24c1495e1f8508a06d56ab)

Checking whether exactly a given number of items satisfy a predicate can raise an exception for negative counts. A negative match count can never be satisfied. Keep zero and positive counts working.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |

差异摘要 `31020a8ae780048698f97afb5d0e0117551b00a853f23bceccca5dcc49dd9f35`

```diff
--- a/more_itertools/more.py
+++ b/more_itertools/more.py
@@ -3080,7 +3080,7 @@
     so avoid calling it on infinite iterables.

     """
-    return ilen(islice(filter(predicate, iterable), n + 1)) == n
+    return n >= 0 and (ilen(islice(filter(predicate, iterable), n + 1)) == n)


 def circular_shifts(iterable, steps=1):
```

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 模型选取或重写 | 模型编写 | 保留通过 | 通过 |
| 初稿后按序尝试 | 模型编写 | 保留通过 | 通过 |

差异摘要 `a0101b442e339373f8859dfd4658cd897cf4282a7a324b6886b05bffc6c1b1de`

```diff
--- a/more_itertools/more.py
+++ b/more_itertools/more.py
@@ -3080,7 +3080,7 @@
     so avoid calling it on infinite iterables.

     """
-    return ilen(islice(filter(predicate, iterable), n + 1)) == n
+    return ilen(islice(filter(predicate, iterable), n + 1)) == n if n >= 0 else False


 def circular_shifts(iterable, steps=1):
```

### 反例纠错主组 F15 · pypa/packaging · `_format_marker`

[父版本 c4fb81ff6e](https://github.com/pypa/packaging/tree/c4fb81ff6eba16fdd24d50e9d9d002fdbece6dd4)

Serializing a marker can drop required parentheses from a nested boolean group when it is enclosed in an extra list. Preserve evaluation order inside a larger expression without adding brackets around a redundant outer group.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |
| 初稿后按序尝试 | 模型编写 | 保留通过 | 通过 |
| 模型选取或重写 | 模型编写 | 保留通过 | 通过 |

差异摘要 `4bb69f3ac8dc421e34824a62ec140f85297ffcab95f4b90beb883f8c83a1fcbd`

```diff
--- a/src/packaging/markers.py
+++ b/src/packaging/markers.py
@@ -197,7 +197,7 @@
         and len(marker) == 1
         and isinstance(marker[0], (list, tuple))
     ):
-        return _format_marker(marker[0])
+        return _format_marker(marker[0], first=first)

     if isinstance(marker, list):
         inner = (_format_marker(m, first=False) for m in marker)
```

### 反例纠错主组 F16 · mahmoud/boltons · `Stats._calc_pearson_type`

[父版本 3913220988](https://github.com/mahmoud/boltons/tree/3913220988e1e7c80620796fdcb4f74eb598d179)

Pearson type classification crashes for a zero denominator at certain skewness and kurtosis pairs. At this boundary the type should be the limiting beta classification. Ordinary distributions must retain their classification.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |
| 模型选取或重写 | 模型选取 | 保留通过 | 通过 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 通过 |

差异摘要 `acc747bade53faab7503c2e883bc5fa3d31012c80e57e87e83cf19fca5adcf78`

```diff
--- a/boltons/statsutils.py
+++ b/boltons/statsutils.py
@@ -466,6 +466,7 @@
         elif round(c2, precision) == 0:
             return 3  # Gamma
         else:
+            if 4 * c0 * c2 == 0: return 1
             k = c1 ** 2 / (4 * c0 * c2)
             if k < 0:
                 return 1  # Beta
```

### 反例纠错主组 F19 · pallets/click · `OptionParser._process_args_for_options`

[父版本 ed9594d320](https://github.com/pallets/click/tree/ed9594d32060466a1c5763fb36e39e5dbec51306)

Parsing options treats a standalone dash as a long option even though it is a positional argument. Preserve end-of-options handling, short flags, long options and the parser setting for interspersed arguments.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 通过 |
| 模型选取或重写 | 模型选取 | 保留通过 | 通过 |

差异摘要 `58b918650c0d0dbd7fc4562284c097de6b84cf74980d7331318891f7939117f7`

```diff
--- a/click/parser.py
+++ b/click/parser.py
@@ -185,7 +185,7 @@
             if arg == '--':
                 del state.rargs[0]
                 return
-            elif arg[0:2] in self._opt_prefixes:
+            elif len(arg) >= 2 and arg[0:2] in self._opt_prefixes:
                 # process a single long option (possibly with value(s))
                 self._process_long_opt(state)
             elif arg[:1] in self._opt_prefixes and len(arg) > 1:
```

### 反例纠错主组 F21 · pypa/packaging · `Requirement._iter_parts`

[父版本 8f13a4309a](https://github.com/pypa/packaging/tree/8f13a4309aa620bf643cd508304f783b456e8c49)

Stringifying a direct reference requirement attaches the at sign to the package name or extras. Keep a separating space on each side of the at sign and preserve all marker, extras and specifier formatting.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |
| 初稿后按序尝试 | 模型编写 | 保留通过 | 通过 |
| 模型选取或重写 | 模型编写 | 保留通过 | 通过 |

差异摘要 `08e90c4c327a7a787053fb17e09519e1c42bc235e29dd510769fc94240409dce`

```diff
--- a/src/packaging/requirements.py
+++ b/src/packaging/requirements.py
@@ -57,7 +57,7 @@
             yield str(self.specifier)

         if self.url:
-            yield f"@ {self.url}"
+            yield f' @ {self.url}'
             if self.marker:
                 yield " "

```

### 反例纠错主组 F24 · more-itertools/more-itertools · `zip_broadcast`

[父版本 cb8c8e1750](https://github.com/more-itertools/more-itertools/tree/cb8c8e1750b0a077bc62f8ad426cc5f1339942d8)

Broadcasting zip emits an empty tuple when called with no objects. As with ordinary zip, iteration should end immediately with or without strict mode and string broadcasting. Keep scalar-only calls and mixed sequences supported.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |
| 模型选取或重写 | 模型选取 | 保留通过 | 通过 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 通过 |

差异摘要 `5e9f86b3750054884881613f388328cb28eb68dc3fa1284b2e237d0c01a88bf7`

```diff
--- a/more_itertools/more.py
+++ b/more_itertools/more.py
@@ -4039,6 +4039,7 @@
     # If all the objects were scalar, we just emit them as a tuple.
     # Otherwise we zip the collected iterable objects.
     if all_scalar:
+        if not objects: return
         yield tuple(objects)
     else:
         yield from zip(*(it for it, is_it in iterables))
```

## 反例纠错补充组

6 道题有提交，合计 18 份，按同题相同差异合并后展示 7 份。

### 反例纠错补充组 F02 · pypa/packaging · `_Validator._invalid_metadata`

[父版本 30824d9e3b](https://github.com/pypa/packaging/tree/30824d9e3b33372a81af5e7a1d7e2ceb95e348c6)

Metadata validation can corrupt a diagnostic when the invalid user data contains braces. The supplied message is already complete. Preserve it exactly, including brace pairs and literal placeholders, with the original field name and cause.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 未通过 |
| 模型选取或重写 | 模型选取 | 保留通过 | 未通过 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 未通过 |

差异摘要 `55b9e2ddeeda25c465748ab34d5eb6527dc733cb0efc7369f4a5f43d560441da`

```diff
--- a/src/packaging/metadata.py
+++ b/src/packaging/metadata.py
@@ -593,9 +593,7 @@
     def _invalid_metadata(
         self, msg: str, cause: Exception | None = None
     ) -> InvalidMetadata:
-        exc = InvalidMetadata(
-            self.raw_name, msg.format_map({"field": repr(self.raw_name)})
-        )
+        exc = InvalidMetadata(self.raw_name, msg)
         exc.__cause__ = cause
         return exc

```

### 反例纠错补充组 F05 · pypa/packaging · `sys_tags`

[父版本 0726512929](https://github.com/pypa/packaging/tree/07265129295b4b95b9143b50e3ce4709f31a8c49)

When computing supported wheel tags for non-CPython interpreters, explicitly requesting warnings has no effect. Respect the request on the generic path and preserve tag order and the default behavior.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 缺少依赖 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 缺少依赖 |
| 模型选取或重写 | 模型选取 | 保留通过 | 缺少依赖 |

差异摘要 `935971fcf4de8f2a56bfbb568d84542e756095887ceed70bc35354261bf49ea7`

```diff
--- a/src/packaging/tags.py
+++ b/src/packaging/tags.py
@@ -897,7 +897,7 @@
     if interp_name == "cp":
         yield from cpython_tags(warn=warn)
     else:
-        yield from generic_tags()
+        yield from generic_tags(warn=warn)

     if interp_name == "pp":
         interp = "pp3"
```

### 反例纠错补充组 F09 · more-itertools/more-itertools · `nth_combination`

[父版本 fa3b62edda](https://github.com/more-itertools/more-itertools/tree/fa3b62edda0a149aa4fa0450fc5fd928e064a22b)

A direct combination lookup with a size larger than its pool gives a value error instead of the same indexing error as looking up a position in an empty list of combinations. Negative sizes still use the standard combinatorics error.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |

差异摘要 `423c9526ed87a1698ea2b94112616d19fc3bce3c72e3dc160aaf448324a60f30`

```diff
--- a/more_itertools/recipes.py
+++ b/more_itertools/recipes.py
@@ -653,7 +653,7 @@
     pool = tuple(iterable)
     n = len(pool)
     if (r < 0) or (r > n):
-        raise ValueError
+        raise ValueError if r < 0 else IndexError

     c = comb(n, r)

```

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 初稿后按序尝试 | 模型编写 | 仅公开通过 | 未通过 |
| 模型选取或重写 | 模型编写 | 仅公开通过 | 未通过 |

差异摘要 `9c44ac29713b1b421677a42a23766fd4bd276608e4dceb6e1360da4cee166f14`

```diff
--- a/more_itertools/recipes.py
+++ b/more_itertools/recipes.py
@@ -653,7 +653,7 @@
     pool = tuple(iterable)
     n = len(pool)
     if (r < 0) or (r > n):
-        raise ValueError
+        raise IndexError

     c = comb(n, r)

```

### 反例纠错补充组 F14 · pypa/packaging · `_Validator._process_dynamic`

[父版本 2b06f90cbe](https://github.com/pypa/packaging/tree/2b06f90cbe2ffbde64ea23ca36c96c35e2aca05a)

Invalid dynamic metadata diagnostics currently show the entire input list. Identify the particular invalid field, including when valid fields precede it. Preserve case normalization and the distinction between a forbidden field and an unknown one.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 仅公开通过 | 通过 |
| 模型选取或重写 | 模型选取 | 仅公开通过 | 通过 |
| 初稿后按序尝试 | 规则选取 | 仅公开通过 | 通过 |

差异摘要 `27a9d3dba9d628ab6118ca81bd1a72563763d6d1d69a11b230e25d7d2b0b4b42`

```diff
--- a/src/packaging/metadata.py
+++ b/src/packaging/metadata.py
@@ -588,9 +588,7 @@
     def _process_dynamic(self, value: list[str]) -> list[str]:
         for dynamic_field in map(str.lower, value):
             if dynamic_field in {"name", "version", "metadata-version"}:
-                raise self._invalid_metadata(
-                    f"{value!r} is not allowed as a dynamic field"
-                )
+                raise self._invalid_metadata(f'{dynamic_field!r} is not allowed as a dynamic field')
             elif dynamic_field not in _EMAIL_TO_RAW_MAPPING:
                 raise self._invalid_metadata(f"{value!r} is not a valid dynamic field")
         return list(map(str.lower, value))
```

### 反例纠错补充组 F15 · more-itertools/more-itertools · `strictly_n`

[父版本 086c540456](https://github.com/more-itertools/more-itertools/tree/086c54045678590da373ab327ff375e1e9c7ba07)

The exact-count iterator invokes the short-input callback once per missing item when that callback returns normally. Invoke it only once, leave yielded items intact and preserve overflow notification.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 通过 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 通过 |
| 模型选取或重写 | 模型选取 | 保留通过 | 通过 |

差异摘要 `52f32a559ba66ddd2bb7a2ca5d4b56dbd958af10b10fca7e883b381745c9d291`

```diff
--- a/more_itertools/more.py
+++ b/more_itertools/more.py
@@ -656,6 +656,7 @@
             item = next(it)
         except StopIteration:
             too_short()
+            return
         else:
             yield item

```

### 反例纠错补充组 F16 · more-itertools/more-itertools · `distinct_permutations`

[父版本 d6e7734110](https://github.com/more-itertools/more-itertools/tree/d6e773411087fa494991d7a8ad81e6a9ad5ddd56)

With an explicit length of one and a single input element, generating distinct permutations produces a list where other sizes produce hashable tuples. Keep the tuple contract for every result, including a single object, while preserving empty and repeated inputs.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 纯规则 | 规则选取 | 保留通过 | 回执未通过核对 |
| 模型选取或重写 | 模型选取 | 保留通过 | 回执未通过核对 |
| 初稿后按序尝试 | 规则选取 | 保留通过 | 回执未通过核对 |

差异摘要 `71815298c255a63c3a53af2b20d1cc4ba5e6fa8ee6be84de52779f6ebef1748c`

```diff
--- a/more_itertools/more.py
+++ b/more_itertools/more.py
@@ -610,7 +610,7 @@
     if r > item_count:
         return iter(())
     initial_depth = r - 1 if (r == item_count) else r
-    return (res[:r] for res in helper(sorted_items, initial_depth))
+    return (tuple(res[:r]) for res in helper(sorted_items, initial_depth))


 def intersperse(e, iterable, n=1):
```

## 根因诊断主组

5 道题有提交，合计 9 份，按同题相同差异合并后展示 5 份。

### 根因诊断主组 F05 · pypa/packaging · `generic_tags`

[父版本 b097450461](https://github.com/pypa/packaging/tree/b097450461523502ada842f98274449ad74ff1ff)

Asking for generic wheel tags with an explicitly empty platform list unexpectedly returns host platform tags. Honor the supplied iterable even if empty. Only omitted platform selection should use local defaults. Preserve the implicit none ABI.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 直接编辑 | 模型编写 | 保留通过 | 缺少依赖 |

差异摘要 `6029bab4e89de192a124e023380217ee027ce3b6a34663c5309dd3ff192b937e`

```diff
--- a/src/packaging/tags.py
+++ b/src/packaging/tags.py
@@ -555,7 +555,7 @@
         interp_version = interpreter_version(warn=warn)
         interpreter = f"{interp_name}{interp_version}"
     abis = _generic_abi() if abis is None else list(abis)
-    platforms = list(platforms or platform_tags())
+    platforms = list(platforms or []) if platforms is not None else list(platform_tags())
     if "none" not in abis:
         abis.append("none")
     for abi in abis:
```

### 根因诊断主组 F06 · pallets/click · `_length_hint`

[父版本 79e80fe693](https://github.com/pallets/click/tree/79e80fe69381ca091036e40621775d10029b93f2)

When progress display asks a Python 3 iterator for its length hint, even an ordinary nonnegative integer can trigger NameError. Use valid hints and ignore invalid or missing ones. Objects with a real length should still work.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 先诊断再编辑 | 模型编写 | 保留通过 | 修复版失败 |
| 直接编辑 | 模型编写 | 保留通过 | 修复版失败 |

差异摘要 `eac03f753f0ac2abe572db056a9c727dc8e74807d62d7ca3ef6722bf39becaf6`

```diff
--- a/click/_termui_impl.py
+++ b/click/_termui_impl.py
@@ -40,9 +40,7 @@
             hint = get_hint(obj)
         except TypeError:
             return None
-        if hint is NotImplemented or \
-           not isinstance(hint, (int, long)) or \
-           hint < 0:
+        if hint is NotImplemented or not isinstance(hint, (int, int)) or hint < 0:
             return None
         return hint

```

### 根因诊断主组 F14 · more-itertools/more-itertools · `exactly_n`

[父版本 f75535b5ed](https://github.com/more-itertools/more-itertools/tree/f75535b5ed95394a3a24c1495e1f8508a06d56ab)

Checking whether exactly a given number of items satisfy a predicate can raise an exception for negative counts. A negative match count can never be satisfied. Keep zero and positive counts working.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 先诊断再编辑 | 模型编写 | 保留通过 | 通过 |
| 直接编辑 | 模型编写 | 保留通过 | 通过 |

差异摘要 `a0101b442e339373f8859dfd4658cd897cf4282a7a324b6886b05bffc6c1b1de`

```diff
--- a/more_itertools/more.py
+++ b/more_itertools/more.py
@@ -3080,7 +3080,7 @@
     so avoid calling it on infinite iterables.

     """
-    return ilen(islice(filter(predicate, iterable), n + 1)) == n
+    return ilen(islice(filter(predicate, iterable), n + 1)) == n if n >= 0 else False


 def circular_shifts(iterable, steps=1):
```

### 根因诊断主组 F15 · pypa/packaging · `_format_marker`

[父版本 c4fb81ff6e](https://github.com/pypa/packaging/tree/c4fb81ff6eba16fdd24d50e9d9d002fdbece6dd4)

Serializing a marker can drop required parentheses from a nested boolean group when it is enclosed in an extra list. Preserve evaluation order inside a larger expression without adding brackets around a redundant outer group.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 直接编辑 | 模型编写 | 保留通过 | 通过 |
| 先诊断再编辑 | 模型编写 | 保留通过 | 通过 |

差异摘要 `4bb69f3ac8dc421e34824a62ec140f85297ffcab95f4b90beb883f8c83a1fcbd`

```diff
--- a/src/packaging/markers.py
+++ b/src/packaging/markers.py
@@ -197,7 +197,7 @@
         and len(marker) == 1
         and isinstance(marker[0], (list, tuple))
     ):
-        return _format_marker(marker[0])
+        return _format_marker(marker[0], first=first)

     if isinstance(marker, list):
         inner = (_format_marker(m, first=False) for m in marker)
```

### 根因诊断主组 F21 · pypa/packaging · `Requirement._iter_parts`

[父版本 8f13a4309a](https://github.com/pypa/packaging/tree/8f13a4309aa620bf643cd508304f783b456e8c49)

Stringifying a direct reference requirement attaches the at sign to the package name or extras. Keep a separating space on each side of the at sign and preserve all marker, extras and specifier formatting.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 直接编辑 | 模型编写 | 保留通过 | 通过 |
| 先诊断再编辑 | 模型编写 | 保留通过 | 通过 |

差异摘要 `08e90c4c327a7a787053fb17e09519e1c42bc235e29dd510769fc94240409dce`

```diff
--- a/src/packaging/requirements.py
+++ b/src/packaging/requirements.py
@@ -57,7 +57,7 @@
             yield str(self.specifier)

         if self.url:
-            yield f"@ {self.url}"
+            yield f' @ {self.url}'
             if self.marker:
                 yield " "

```

## 根因诊断补充组

3 道题有提交，合计 3 份，按同题相同差异合并后展示 3 份。

### 根因诊断补充组 F05 · pypa/packaging · `sys_tags`

[父版本 0726512929](https://github.com/pypa/packaging/tree/07265129295b4b95b9143b50e3ce4709f31a8c49)

When computing supported wheel tags for non-CPython interpreters, explicitly requesting warnings has no effect. Respect the request on the generic path and preserve tag order and the default behavior.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 直接编辑 | 模型编写 | 保留通过 | 缺少依赖 |

差异摘要 `935971fcf4de8f2a56bfbb568d84542e756095887ceed70bc35354261bf49ea7`

```diff
--- a/src/packaging/tags.py
+++ b/src/packaging/tags.py
@@ -897,7 +897,7 @@
     if interp_name == "cp":
         yield from cpython_tags(warn=warn)
     else:
-        yield from generic_tags()
+        yield from generic_tags(warn=warn)

     if interp_name == "pp":
         interp = "pp3"
```

### 根因诊断补充组 F09 · more-itertools/more-itertools · `nth_combination`

[父版本 fa3b62edda](https://github.com/more-itertools/more-itertools/tree/fa3b62edda0a149aa4fa0450fc5fd928e064a22b)

A direct combination lookup with a size larger than its pool gives a value error instead of the same indexing error as looking up a position in an empty list of combinations. Negative sizes still use the standard combinatorics error.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 直接编辑 | 模型编写 | 仅公开通过 | 未通过 |

差异摘要 `9c44ac29713b1b421677a42a23766fd4bd276608e4dceb6e1360da4cee166f14`

```diff
--- a/more_itertools/recipes.py
+++ b/more_itertools/recipes.py
@@ -653,7 +653,7 @@
     pool = tuple(iterable)
     n = len(pool)
     if (r < 0) or (r > n):
-        raise ValueError
+        raise IndexError

     c = comb(n, r)

```

### 根因诊断补充组 F14 · pypa/packaging · `_Validator._process_dynamic`

[父版本 2b06f90cbe](https://github.com/pypa/packaging/tree/2b06f90cbe2ffbde64ea23ca36c96c35e2aca05a)

Invalid dynamic metadata diagnostics currently show the entire input list. Identify the particular invalid field, including when valid fields precede it. Preserve case normalization and the distinction between a forbidden field and an unknown one.

| 策略 | 来源 | 样例判定 | 上游检查 |
|---|---|---|---|
| 直接编辑 | 模型编写 | 仅公开通过 | 通过 |

差异摘要 `48d766f700eaf7e69d192fee012be8a0fa9e3df438be41dfe5bb0f40312013f8`

```diff
--- a/src/packaging/metadata.py
+++ b/src/packaging/metadata.py
@@ -588,9 +588,7 @@
     def _process_dynamic(self, value: list[str]) -> list[str]:
         for dynamic_field in map(str.lower, value):
             if dynamic_field in {"name", "version", "metadata-version"}:
-                raise self._invalid_metadata(
-                    f"{value!r} is not allowed as a dynamic field"
-                )
+                raise self._invalid_metadata(f"{dynamic_field!r} is not allowed as a dynamic field")
             elif dynamic_field not in _EMAIL_TO_RAW_MAPPING:
                 raise self._invalid_metadata(f"{value!r} is not a valid dynamic field")
         return list(map(str.lower, value))
```
