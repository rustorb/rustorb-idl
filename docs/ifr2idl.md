# IFR から IDL への書き戻し（rustorb-ifr2idl）

Dec 15, 2026 · @ysuga · [rustorb#309](https://github.com/rustorb/rustorb/issues/309)（計画 [rustorb#301](https://github.com/rustorb/rustorb/issues/301)）

`rustorb-ifr2idl` は、Interface Repository（IFR）の中身を IDL のテキストに書き戻すコマンド。複数のホストの IFR を読み、同じリポジトリ ID で中身が違う定義を見つけたら止まる。設計は rustorb の [docs/interface-repository.md](https://github.com/rustorb/rustorb/blob/main/docs/interface-repository.md)「IFR から IDL への書き戻し」。

## 使い方

```sh
pip install rustorb-idl[ifr]      # IFR を読むときは rustorb パッケージも入る
rustorb-ifr2idl corbaloc::hostA:12809/InterfaceRepository \
                corbaloc::hostB:12809/InterfaceRepository -o idl/
rustorb-idl -bpython -C gen -I idl idl/RTC.idl
```

```
rustorb-ifr2idl [オプション] SOURCE...
  SOURCE            IFR の参照（corbaloc:、corbaname:、IOR:）か、IFR データファイル（*.ifr.json）
  -o DIR            最上位の module ごとに1ファイル（DIR/<module>.idl）
  --single FILE     1つのファイルに出す
                    （-o も --single もなければ標準出力に出す）
  --id ID           この定義と、それが使う定義だけ（複数可。入れ子の定義なら外側ごと）
  --module NAME     この module（A::B のようなスコープ名も可）と、それが使う定義だけ（複数可）
  -b BACKEND        書いた IDL を rustorb-idl -bBACKEND に渡す（-W、-C はそのまま渡す）
  --orb-arg=ARG     IFR を読む ORB への引数（--orb-arg=-ORBtraceLevel --orb-arg=10 のように1つずつ。複数可）
```

- IFR データファイル（`rustorb-idl -bifr` の出力）だけを読むなら ORB は要らない。IFR の参照を読むときは rustorb の Python パッケージの IFR スタブ（`CORBA.Repository` など）を使う。`pip install rustorb-idl[ifr]` で入る（IFR スタブが入るのは rustorb 0.9.1 の次のリリースから）
- 中は「ソース → モデル」と「モデル → IDL」の2段。IFR は `contents(dk_all, true)` でたどり、定義ごとに `describe`（属性は `describe_attribute`、valuetype は `describe_ext_value`）を1回呼んでデータファイルと同じ形にする。型は TypeCode から作るので、型ごとの呼び出しはない
- 終了コード：0 は成功、1 は食い違い・読めないソース・IDL で書けない定義、2 は使い方の誤り。`-b` のときは backend の終了コード

## 書き出す IDL

`tests/golden/ifr2idl/` に例がある（`tests/idl/IfrMapping.idl` と `tests/idl/Ifr2Idl.idl` を `-bifr` にかけ、`-o` で書き戻したもの）。

- **順番**：元の宣言の順を保ち、使う定義が後ろにあるときだけ前に出す。module は必要なら開き直す
- **前方宣言**：interface と valuetype は、参照する側の後ろで定義されるなら前方宣言を出す（互いに参照する interface）。sequence を通して互いに参照する struct・union も前方宣言で書く
- **名前**：参照は、その場所で同じものを指す一番短い名前で書く（`IfrCommon::Time`、同じ module の中なら `Time`）。基底の interface から見えている名前も考える。短い名前が別のものを指すときは長くし、最後は `::` から始まる絶対名
- **リポジトリ ID**：最上位の module（module の外の定義はその定義）の ID から `#pragma prefix` を決める。中の定義で ID が既定の形（prefix＋スコープ名、版 1.0）と違うものは、定義の直後に `#pragma version`（版だけ違う）か `#pragma ID` を出す。valuetype の state member の ID は `-bifr` が valuetype の ID から決めるので出さない
- **入れ子の型**：struct・union・exception の中の型は、最初にそれを使うメンバーの位置に書く（`struct Payload { long value; } payload;`）。どのメンバーも使っていない入れ子の型は IDL で書けないのでエラーにする
- **値**：定数とラベルは値で書く。`long long` は文字列から、`fixed` は `12.50d`、文字と文字列は `\\`・`\"`・`\'`・`\t` などと `\xHH`（`wchar`・`wstring` は `\uHHHH` も）でエスケープする。NaN と無限大は IDL のリテラルがないのでエラー

### `-o DIR` のファイル

- 最上位の module ごとに `<module>.idl`、module の外の定義は `_GlobalIDL.idl`。それぞれインクルードガードを持つ
- 他のファイルの定義を使うときは `#include` する。定義そのもの（struct のメンバーの型、基底の interface など）が要るファイルは先頭で、interface と valuetype の参照だけなら前方宣言を書いてファイルの最後で include する。どのファイルを先に読んでも、それぞれのファイルが単独で通る
- 互いの定義そのものが要る module（`A` の struct が `B` の struct を使い、`B` の struct が `A` の別の struct を使う）は、別のファイルにすると include が回るので、先に出てくる module のファイルにまとめる
- `-b` は書いたファイルごとに backend を呼ぶ。`-o` も `--single` もない `-b` は一時ディレクトリに module ごとに書いて渡す

## 複数のソースと食い違い

ソースを順に読み、module はスコープ名でまとめる。

- 同じリポジトリ ID の定義は構造で比べる。定義元のファイル名（`file`）と、interface・valuetype などの `contents` の並び順は比べない。struct のメンバーや操作の引数の順は比べる
- 同じスコープ名で ID が違う定義（版だけ違うものを含む）も食い違い
- 片方のソースにしかない定義は食い違いではなく、合わせて出す
- 食い違いが1つでもあれば、ID・スコープ名・どのソースどうしか・違う箇所（`members[code].type.kind: "long" in A, "short" in B` のように）を標準エラーに出し、IDL は書かずに終了コード 1

## 失われるもの

コメント、`#include` の構成とファイルの分け方、アノテーション、マクロと `#ifdef`、定数式（値だけが残る）。`-o` のファイルは module 単位に分け直したもので、元のファイルとは対応しない。

往復のテスト（`python/tests/test_ifr2idl.py`）：

- golden の IDL（`IfrMapping.idl`、`CosNaming.idl`、InteropTest、ValueTest）は、IDL → `-bifr` → 書き戻し（`--single`）→ `-bifr` で、`file` を除いて同じデータファイルになる
- 並べ替えが要る `tests/idl/Ifr2Idl.idl` と `-o` の出力は、定義の集合が同じになる（並び順は変わることがある）
- `RUSTORB_SRC` に rustorb のチェックアウト（`python/build-native.sh` と `cargo build -p rustorb-ifr --bin rustorb-ifr` 済み）があれば、golden のデータファイルを読ませた rustorb-ifr を立て、IFR から読んだモデルがファイルから読んだものと同じになること、同じ IDL が書けることを確かめる（CI の「Generated code against rustorb main」）
