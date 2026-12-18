"""Site types Laya classifies into, and the fields each type gets.

Each field has a `kind` that decides how candidates are found (candidates.py)
and a `question` Laya answers when more than one candidate survives.
"""

SITE_TYPES = {
    "ecommerce_product": "a single product for sale: price, add to cart, reviews",
    "ecommerce_listing": "search results or a category grid of many products",
    "real_estate_listing": "one home or property for sale or rent: beds, baths, area, address",
    "real_estate_search": "many properties on a map or list",
    "job_posting": "one job ad: title, company, location, salary, apply",
    "job_search": "a list of many job ads",
    "news_article": "one news story or blog post with headline, author, date",
    "news_index": "a news homepage or section front listing many stories",
    "local_business": "one restaurant, shop or service: address, hours, phone, reviews",
    "hotel_or_travel": "one hotel, flight or holiday offer: price per night, location, rating",
    "event": "one event: date, venue, tickets",
    "recipe": "a cooking recipe: ingredients, cook time, servings",
    "vehicle_listing": "one car or vehicle for sale: price, mileage, year, make, model",
    "media_title": "a film, TV show, video game, mobile app, book or music page: rating, release date, creator",
    "financial_quote": "a stock, fund, currency or cryptocurrency price quote: price, % change, market cap, chart",
    "software_package": "a developer code library or package page (PyPI, npm, GitHub repository) or a B2B SaaS tool profile",
    "course": "an online course: provider, duration, rating, price",
    "reference_article": "an encyclopedia or documentation article",
    "other": "anything else",
}

F = lambda name, kind, question, **kw: {"name": name, "kind": kind, "question": question, **kw}

COMMON = [F("title", "title", "Which is the main title of this page?")]

FIELDS = {
    # required=True: every product page has it, so the engine fills it from the best candidate even when Laya is unsure
    # (flagged low-confidence) instead of leaving it empty (24 Oct 2026: every product page carries every required field)
    "ecommerce_product": [F("title", "title", "Which is the main title of this page?", required=True)] + [
        F("price", "price", "Which is the current selling price of the main product?", required=True),
        F("original_price", "price", "Which is the old or list price before discount (not the current price)?", optional=True),
        F("currency", "currency", None, required=True),
        F("in_stock", "bool", "Is the main product in stock and available to buy?", required=True),
        F("rating", "rating", "Which is the product's average star rating?"),
        F("review_count", "count", "Which is the number of reviews or ratings of the product?"),
        F("brand", "org", "Which is the brand or manufacturer of the product?", required=True),
        F("sku", "code", "Which is the product code, SKU, UPC or ASIN?", required=True),
        F("description", "text", "Which text is the description of the main product?", required=True),
        F("image", "image", "Which is the main photo of the product?", required=True),
        F("breadcrumbs", "breadcrumbs", None),
    ],
    "real_estate_listing": [F("title", "title", "Which is the main title of this page?", required=True)] + [
        F("price", "price", "Which is the asking price or rent of the property?", required=True),
        F("currency", "currency", None, required=True),
        F("bedrooms", "beds", "How many bedrooms?", required=True),
        F("bathrooms", "baths", "How many bathrooms?", required=True),
        F("area", "area", "Which is the floor area of the property?", required=True),
        F("address", "address", "Which is the property's address?", required=True),
        F("description", "text", None),
        F("image", "image", None),
    ],
    "job_posting": COMMON + [
        F("company", "org", "Which company is hiring?"),
        F("location", "address", "Where is the job located?"),
        F("salary", "price", "Which is the salary or pay range?", optional=True),
        F("currency", "currency", None),
        F("remote", "bool", "Can this job be done fully remotely?"),
        F("date_posted", "date", "When was the job posted?"),
        F("description", "text", None),
    ],
    "news_article": COMMON + [
        F("author", "person", "Who wrote this article?"),
        F("published", "date", "When was the article published?"),
        F("section", "section", None),
        F("description", "text", None),
        F("image", "image", None),
    ],
    "local_business": COMMON + [
        F("rating", "rating", "Which is the business's average star rating?"),
        F("review_count", "count", "How many reviews does the business have?"),
        F("address", "address", "Which is the business address?"),
        F("phone", "phone", "Which is the business phone number?"),
        F("price_range", "price_range", None),
        F("description", "text", None),
    ],
    "hotel_or_travel": COMMON + [
        F("price", "price", "Which is the price (per night or per trip)?", optional=True),
        F("currency", "currency", None),
        F("rating", "rating", "Which is the average guest rating?"),
        F("review_count", "count", "How many reviews?"),
        F("address", "address", "Where is it located?"),
        F("description", "text", None),
        F("image", "image", None),
    ],
    "event": COMMON + [
        F("start_date", "date", "When does the event start?"),
        F("venue", "address", "Where is the event held?"),
        F("price", "price", "How much is a ticket?", optional=True),
        F("currency", "currency", None),
        F("organizer", "org", "Who organizes the event?"),
        F("description", "text", None),
    ],
    "recipe": COMMON + [
        F("description", "text", None),
        F("ingredients", "list", None),
        F("instructions", "steps", None),
        F("total_time", "duration", "How long does the recipe take in total?"),
        F("prep_time", "duration_prep", None),
        F("cook_time", "duration_cook", None),
        F("servings", "servings", "How many servings does it make?"),
        F("calories", "calories", None),
        F("rating", "rating", "Which is the recipe's average rating?"),
        F("review_count", "count", "How many ratings or reviews?"),
        F("author", "person", "Who created the recipe?"),
        F("category", "category", None),
        F("cuisine", "cuisine", None),
        F("image", "image", None),
    ],
    "vehicle_listing": COMMON + [
        F("price", "price", "Which is the vehicle's asking price?"),
        F("currency", "currency", None),
        F("mileage", "mileage", "Which is the vehicle's mileage?"),
        F("year", "year", "Which is the model year?"),
        F("dealer", "org", "Who is selling the vehicle?"),
        F("description", "text", None),
        F("image", "image", None),
    ],
    "media_title": COMMON + [
        F("rating", "rating", "Which is the average rating?"),
        F("review_count", "count", "How many ratings or reviews?"),
        F("release_date", "date", "When was it released?"),
        F("creator", "person", "Who made it (director, author, developer)?"),
        F("price", "price", "How much does it cost?", optional=True),
        F("currency", "currency", None),
        F("description", "text", None),
        F("image", "image", None),
    ],
    "financial_quote": COMMON + [
        F("price", "price", "Which is the current price or quote?"),
        F("currency", "currency", None),
        F("change_percent", "percent", "Which is today's percentage change?"),
        F("market_cap", "bigmoney", "Which is the market capitalization?"),
    ],
    "software_package": COMMON + [
        F("version", "version", "Which is the latest version?"),
        F("license", "license", None),
        F("description", "text", None),
    ],
    "course": COMMON + [
        F("provider", "org", "Which organization offers the course?"),
        F("rating", "rating", "Which is the course rating?"),
        F("review_count", "count", "How many ratings?"),
        F("duration", "duration", "How long does the course take?"),
        F("description", "text", None),
    ],
    "reference_article": COMMON + [
        F("description", "text", None),
        F("image", "image", None),
    ],
    # 16 Dec 2026: a forum thread or a question page (DiscussionForumPosting, Question, SocialMediaPosting). Not in
    # SITE_TYPES: the general type question is unchanged; the page type is given by the caller (FORCE_TYPE) or a router.
    "discussion": COMMON + [
        F("author", "poster", "Who wrote the first post of this thread?"),
        F("published", "date", "When was the first post written?"),
        F("reply_count", "replies", "How many replies, answers or comments does this thread have?"),
        F("description", "text", None),
    ],
}

# listing / index pages: title + the repeated items
for t in ("ecommerce_listing", "real_estate_search", "job_search", "news_index", "other"):
    FIELDS[t] = COMMON + [F("description", "text", None), F("items", "items", None)]
