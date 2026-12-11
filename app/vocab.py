# -*- coding: utf-8 -*-
"""设计语言词表：类型 / 设计语言 / 场景（中文标签 + CLIP 零样本英文提示）。

提示词写法说明（经验值，很重要）：
1. 每个标签给 2 条角度互补的英文 prompt，覆盖"构图+配色+质感+时代"等不同侧面；
2. prompt 越具体越好 —— "a minimalist poster, mostly empty white space" 明显优于
   "minimalist design"，后者会被 CLIP 当作万金油描述符，导致所有图都命中它；
3. 中文标签只用于展示，CLIP 只吃英文（openai CLIP 的分词器对中文支持极差）。

分类算法：每个标签取其所有 prompt 的【最大】余弦相似度（max-over-templates），
不做概率求和、不做全库先验校准 —— 实测后者在中小素材库上是负优化。
"""

VOCAB = {
    "类型": [
        ("海报", ["a poster design with headline typography and graphic composition",
                  "a promotional poster layout, bold text and imagery"]),
        ("UI界面", ["a mobile app ui screenshot with buttons and interface panels",
                    "a website interface design, navigation bar cards and controls"]),
        ("产品详情页", ["a long e-commerce product detail page, multiple sections stacked vertically",
                    "a product landing page with feature blocks and product photos"]),
        ("Banner", ["a wide horizontal web banner advertisement, short copy",
                    "a hero banner strip, promo image and call to action"]),
        ("Logo/VI", ["a logo design, symbol and wordmark on a clean field",
                    "brand identity presentation, logo grid and color swatches"]),
        ("插画", ["an editorial illustration, hand drawn artwork with characters",
                  "a digital painting illustration, artistic scene"]),
        ("实拍摄影", ["a professional product photograph, studio lighting on a set",
                  "a lifestyle photograph, real scene with shallow depth of field"]),
        ("包装", ["a product packaging design, box and label artwork",
                  "packaging mockup, dieline print and bag design"]),
    ],

    "设计语言": [
        ("极简", ["a minimalist swiss design poster, mostly empty white space, single small element",
                  "monochrome restrained layout, thin sans serif type, no color accents"]),
        ("新中式", ["new chinese style design, ink wash texture, thin elegant lines, restrained",
                    "chinese oriental luxury poster, subtle gold accents and negative space"]),
        ("国潮", ["guochao chinese trendy design, bold red and gold, traditional motifs with modern energy",
                  "chinese national trend poster, high saturation festive colors, strong graphic shapes"]),
        ("日系", ["japanese design, soft muted beige palette, generous negative space, calm",
                  "japanese minimal packaging, natural tones, subtle typography"]),
        ("孟菲斯", ["memphis design, playful geometric shapes, pastel and bold primary colors, 80s pattern",
                    "bold geometric confetti pattern, squiggles and triangles, retro playful"]),
        ("酸性设计", ["acid graphic design, chrome liquid metal, iridescent neon gradients, y2k",
                      "holographic distorted 3d shapes, surreal vaporwave colors"]),
        ("3D渲染", ["3d render, soft clay shapes, studio lighting, isometric, glossy",
                    "3d illustration, pastel plastic forms, octane render"]),
        ("手绘涂鸦", ["hand drawn doodle, sketchy marker lines, playful scribbles, uneven ink",
                      "naive childlike drawing, rough brush strokes on paper"]),
        ("故障风", ["glitch art, digital distortion, rgb channel shift, broken pixels",
                    "cyberpunk error aesthetic, datamosh artifacts"]),
        ("大字报", ["swiss international typographic poster, huge bold type, grid, red and black",
                    "typography driven poster, massive sans serif letters"]),
        ("水彩", ["watercolor painting, soft washes bleeding, paper texture, translucent pigment",
                  "hand painted watercolor illustration, muted pastel blooms"]),
        ("像素风", ["pixel art, 8-bit sprites, chunky visible pixels, retro game graphics",
                    "dithered pixel illustration, limited color palette"]),
        ("蒸汽波", ["vaporwave aesthetic, retro 80s, pink purple cyan gradient, grid horizon, windows",
                    "synthwave sunset palm, chrome text, pastel retro"]),
        ("轻奢", ["luxury elegant design, gold foil accents, deep navy and gold, premium",
                  "high end luxury branding, serif elegance, black and gold"]),
        ("可爱插画风", ["kawaii cute illustration, pastel pink blue, rounded shapes, big eyes",
                        "cute cartoon characters, soft pastel, playful doodle"]),
        ("商务风", ["corporate business design, deep blue, clean grid, professional chart",
                    "business report style, restrained palette, sans serif, structured layout"]),
    ],

    "场景": [
        ("电商促销", ["e-commerce promotion poster, big sale price tag and discount badge",
                      "shopping festival sale banner, countdown and coupon"]),
        ("品牌宣传", ["brand campaign poster, elegant product showcase, editorial layout",
                      "fashion advertisement, model with brand typography"]),
        ("节日热点", ["holiday festival poster, chinese new year red and gold decoration",
                      "christmas celebration design, snowflakes and festive ornaments"]),
        ("社交媒体", ["social media post design, square format, instagram aesthetic",
                      "xiaohongshu lifestyle post, soft lifestyle photo and caption block"]),
        ("产品介绍", ["product introduction infographic, features listed with icons",
                      "product feature overview, structured blocks with spec text"]),
        ("活动邀请", ["event invitation design, elegant typography, date and venue details",
                      "conference poster, speaker lineup and schedule"]),
        ("餐饮美食", ["food and beverage poster, close up dish photography, appetizing styling",
                      "restaurant menu design, dish photos with price list"]),
        ("母婴儿童", ["baby and kids design, soft pastel colors, playful cute illustration",
                      "children product packaging, gentle rounded shapes"]),
        ("健康医疗", ["healthcare medical design, clean infographic, calm blue and white",
                      "medical report layout, data charts and professional icons"]),
        ("教育文化", ["education culture poster, book cover typography, scholarly layout",
                      "lecture course slide, structured academic content"]),
    ],
}


def build_queries(type_label, scene_label):
    """类型词 + 场景词组合出查询句子（用于关键词搜索场景）"""
    t = type_label or "design"
    s = scene_label or ""
    qs = [f"a {t} design"]
    if s:
        qs.append(f"a {s} poster design")
    return qs


# 「是不是值得参考的品牌作品」—— 找灵感时给候选图打分用（不参与分类）。
# 实测问题：按风格词搜回来的，除了品牌大片，还混着纯风景照、配色卡、图库照片、
# 网页截图和长图文。这些和原图色调可能很像（视觉相似度高），但没有设计可借鉴。
REF_QUALITY = {
    "pos": [
        "a professional brand advertising campaign visual",
        "a high-end commercial product photography with art direction and props",
        "an award-winning graphic design poster",
        "a brand identity and packaging design presentation",
        "an editorial fashion or lifestyle campaign photograph",
        "a creative illustration artwork for a brand",
    ],
    "neg": [
        "a plain landscape photograph of nature scenery",
        "a color palette swatch chart",
        "a cheap promotional flyer template with placeholder text",
        "a generic stock photo",
        "a screenshot of a webpage or mobile app",
        "a text-heavy article image with paragraphs of text",
        "a collage grid of many small thumbnails",
    ],
}
