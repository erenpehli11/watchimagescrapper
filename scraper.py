import os
import sys
import json
import time
import random
import hashlib
import requests
from io import BytesIO

from playwright.sync_api import sync_playwright
from PIL import Image
import pillow_avif  # noqa: F401 - registers AVIF plugin


OUTPUT_DIR = "Watch"
IMAGES_PER_WATCH = 5
BING_IMAGE_URL = "https://www.bing.com/images/search?q={query}&form=HDRSC2"

KNOWN_BRANDS = [
    "Rolex", "Omega", "TAG Heuer", "Breitling", "Cartier",
    "Patek Philippe", "Audemars Piguet", "IWC", "Jaeger-LeCoultre",
    "Panerai", "Hublot", "Tudor", "Longines", "Tissot", "Seiko",
    "Citizen", "Casio", "Hamilton", "Oris", "Zenith", "Vacheron Constantin",
    "A. Lange & Sohne", "Blancpain", "Chopard", "Bulgari", "Piaget",
    "Ulysse Nardin", "Girard-Perregaux", "Bell & Ross", "Frederique Constant",
    "Montblanc", "Rado", "Mido", "Certina", "Swatch", "Nomos",
    "Grand Seiko", "Orient", "Junghans", "Maurice Lacroix", "Baume & Mercier",
    "Raymond Weil", "Movado", "Alpina", "Carl F. Bucherer", "Corum",
    "Doxa", "Ebel", "Glycine", "Graham", "Laco", "Luminox",
    "MeisterSinger", "Muhle Glashutte", "Norqain", "Sinn", "Stowa",
    "Tutima", "Victorinox", "Wenger", "Fortis", "Perrelet",
    "Speake-Marin", "MB&F", "H. Moser & Cie", "Richard Mille",
    "Franck Muller", "Jacob & Co", "Roger Dubuis", "Bovet",
]


def detect_brand(page, ref_number):
    """Detect watch brand from Bing search results page text."""
    try:
        page_text = page.inner_text("body").lower()

        brand_counts = {}
        for brand in KNOWN_BRANDS:
            count = page_text.count(brand.lower())
            if count > 0:
                brand_counts[brand] = count

        if brand_counts:
            return max(brand_counts, key=brand_counts.get)
    except Exception:
        pass

    return "Unknown"


def extract_image_urls(page, ref_number):
    """Extract image URLs from Bing image search results where the reference number appears."""
    image_urls = []
    seen_hashes = set()
    ref_lower = ref_number.lower()

    thumbnails = page.query_selector_all("a.iusc")

    for thumb in thumbnails:
        try:
            m_attr = thumb.get_attribute("m")
            if not m_attr:
                continue

            data = json.loads(m_attr)
            img_url = data.get("murl", "")
            if not img_url:
                continue

            # Check if reference number appears in any metadata
            searchable = " ".join([
                img_url.lower(),
                data.get("purl", "").lower(),
                data.get("t", "").lower(),
                data.get("desc", "").lower(),
            ])

            if ref_lower not in searchable:
                continue

            # Deduplicate
            url_hash = hashlib.md5(img_url.encode()).hexdigest()
            if url_hash in seen_hashes:
                continue
            seen_hashes.add(url_hash)

            image_urls.append(img_url)

            if len(image_urls) >= IMAGES_PER_WATCH * 2:
                break

        except Exception:
            continue

    return image_urls


def scroll_for_more_results(page):
    """Scroll down to load more images."""
    for _ in range(3):
        page.mouse.wheel(0, 3000)
        time.sleep(random.uniform(1.0, 2.0))


def download_and_convert_to_avif(url, save_path):
    """Download an image and convert it to AVIF format."""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
    }

    response = requests.get(url, headers=headers, timeout=15)
    response.raise_for_status()

    img = Image.open(BytesIO(response.content))

    if img.mode != "RGB":
        img = img.convert("RGB")

    img.save(save_path, format="AVIF", quality=80)
    return True


def scrape_watch_images(ref_number):
    """Scrape 5 images for a single watch reference number from Bing."""
    print(f"\n{'='*60}")
    print(f"  Searching: {ref_number}")
    print(f"{'='*60}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(
            viewport={"width": 1920, "height": 1080},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                       "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        )
        page = context.new_page()

        try:
            # Search Bing Images
            url = BING_IMAGE_URL.format(query=ref_number)
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(random.uniform(2.0, 3.0))

            # Dismiss cookie/consent banners if present
            try:
                page.click("#bnp_btn_accept", timeout=3000)
            except Exception:
                pass

            # Detect brand from page content
            brand = detect_brand(page, ref_number)
            print(f"  Brand detected: {brand}")

            # Scroll to load more results
            scroll_for_more_results(page)

            # Extract image URLs containing the reference number
            image_urls = extract_image_urls(page, ref_number)
            print(f"  Found {len(image_urls)} candidate images")

            # Fallback: broader search if no results
            if not image_urls:
                print("  No images with ref in context. Trying broader search...")
                url = BING_IMAGE_URL.format(query=f"{ref_number} watch")
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                time.sleep(random.uniform(2.0, 3.0))
                scroll_for_more_results(page)

                brand_retry = detect_brand(page, ref_number)
                if brand_retry != "Unknown":
                    brand = brand_retry

                image_urls = extract_image_urls(page, ref_number)
                print(f"  Found {len(image_urls)} candidate images (broader search)")

            if not image_urls:
                print(f"  ERROR: No images found for {ref_number}")
                browser.close()
                return False

            # Create directory: Watch/{Brand}/{RefNumber}/
            watch_dir = os.path.join(OUTPUT_DIR, brand, ref_number)
            os.makedirs(watch_dir, exist_ok=True)
            print(f"  Saving to: {watch_dir}/")

            # Download and convert images
            downloaded = 0
            for img_url in image_urls:
                if downloaded >= IMAGES_PER_WATCH:
                    break

                file_name = f"{ref_number} - {downloaded + 1}.avif"
                file_path = os.path.join(watch_dir, file_name)

                try:
                    download_and_convert_to_avif(img_url, file_path)
                    downloaded += 1
                    print(f"  Downloaded: {file_name}")
                except Exception as e:
                    print(f"  Failed to download: {str(e)[:80]}")
                    continue

            print(f"\n  Result: {downloaded}/{IMAGES_PER_WATCH} images saved for {ref_number}")

            if downloaded < IMAGES_PER_WATCH:
                print(f"  WARNING: Only {downloaded} images downloaded for {ref_number}")

        except Exception as e:
            print(f"  ERROR: {e}")
            browser.close()
            return False

        browser.close()
        return downloaded > 0


def main():
    """Entry point - reads reference numbers from file or CLI argument."""
    if len(sys.argv) > 1:
        arg = sys.argv[1]
        if os.path.isfile(arg):
            input_file = arg
        else:
            # Single reference number mode
            print("Watch Image Scraper - Single Reference Mode")
            scrape_watch_images(arg)
            return
    else:
        input_file = "references.txt"

    if not os.path.exists(input_file):
        print(f"ERROR: Input file '{input_file}' not found.")
        print("Usage:")
        print("  python scraper.py                   # reads from references.txt")
        print("  python scraper.py references.txt    # reads from specified file")
        print("  python scraper.py H70455940         # single reference number")
        sys.exit(1)

    with open(input_file, "r") as f:
        refs = [line.strip() for line in f if line.strip() and not line.startswith("#")]

    if not refs:
        print("No reference numbers found in input file.")
        sys.exit(1)

    print("Watch Image Scraper")
    print(f"{'='*60}")
    print(f"  References to process: {len(refs)}")
    print(f"  Images per watch: {IMAGES_PER_WATCH}")
    print(f"  Output format: AVIF")
    print(f"  Output directory: {OUTPUT_DIR}/")
    print(f"{'='*60}")

    success = 0
    failed = 0

    for i, ref in enumerate(refs):
        print(f"\n[{i+1}/{len(refs)}]", end="")
        result = scrape_watch_images(ref)
        if result:
            success += 1
        else:
            failed += 1

        # Random delay between searches to avoid rate limiting
        if i < len(refs) - 1:
            delay = random.uniform(3.0, 6.0)
            print(f"\n  Waiting {delay:.1f}s before next search...")
            time.sleep(delay)

    print(f"\n{'='*60}")
    print(f"  COMPLETE: {success} successful, {failed} failed out of {len(refs)} total")
    print(f"{'='*60}")


if __name__ == "__main__":
    main()
