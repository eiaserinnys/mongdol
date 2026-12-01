# 몽돌 Mongdol

뾰족하게도 둥글게도 쓰는 글꼴. 몽돌은 길형진의 [Pretendard](https://github.com/orioncactus/pretendard)를 바탕으로 만든 한글 글꼴입니다.

[몽돌 직접 써보기](https://mongdol.eiaserinnys.me) | [글꼴 내려받기](https://github.com/eiaserinnys/mongdol/releases/latest)

![몽돌 글꼴 견본: 뾰족하게, 둥글게](docs/specimen.png)

## 가변 축

| 축 | 범위 | 표현 |
| --- | --- | --- |
| `wght` | 45–930 | 가늘게부터 굵게까지 |
| `ROND` | 0–100 | 0 Sharp, 50 Soft, 100 Round |

가변 글꼴과 아홉 가지 고정 굵기를 TTF와 WOFF2로 제공합니다. 고정 굵기는 둥글기 100입니다. 전체 TTF는 릴리스의 `Mongdol.zip`으로 받을 수 있습니다.

## 웹에서 쓰기

```css
@font-face {
  font-family: 'Mongdol';
  src: url('https://mongdol.eiaserinnys.me/fonts/MongdolVariable.woff2') format('woff2');
  font-weight: 45 930;
  font-style: normal;
}

.mongdol {
  font-family: 'Mongdol', sans-serif;
  font-weight: 650;
  font-variation-settings: 'ROND' 50;
}
```

고정 굵기 WOFF2도 같은 `fonts/` 경로에서 사용할 수 있습니다. 예: `Mongdol-Regular.woff2`.

## 둥글기별 고정 글꼴

릴리스에는 둥글기 0, 13, 25, 38, 50, 63, 75, 88과 100 각각에 아홉 굵기의 고정 TTF와 굵기를 조절할 수 있는 가변 TTF가 있습니다. 둥글기 100의 고정 파일은 `Mongdol-Bold.ttf`, 그 밖의 파일은 `Mongdol-R25-Bold.ttf`처럼 이름 붙입니다. 둥글기별 가변 파일의 이름은 `MongdolVariable-R25.ttf`와 같습니다. 굵기 100부터 900까지 아홉 굵기마다 둥글기를 조절할 수 있는 가변 TTF도 있고, 이름은 `MongdolVariable-W400.ttf`와 같습니다. `Mongdol-All.zip`에는 두 축 가변 TTF, 둥글기별 가변 TTF 9개, 굵기별 가변 TTF 9개와 고정 TTF 81개가 들어 있습니다. `Mongdol.zip`은 가변 글꼴과 둥글기 100의 아홉 굵기를 담습니다.

## 소스에서 만들기

Python 가상환경을 만들고 의존성을 설치한 뒤 Pretendard 원본을 가져와 빌드합니다. 전체 글꼴 생성에는 시간이 걸립니다.

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/fetch_source.py
.venv/bin/python scripts/build_full.py --out dist
.venv/bin/python scripts/build_site.py --dist dist --out build/site
```

## 라이선스

[SIL Open Font License 1.1](OFL.txt). Pretendard는 길형진의 저작물입니다. 몽돌은 Pretendard를 바탕으로 한 파생 글꼴입니다.

## English

Mongdol is a Korean typeface derived from Pretendard. Its variable font moves between sharp and round with the `ROND` axis and supports a continuous weight axis. Variable and 81 static styles are available under the SIL Open Font License 1.1.
