#!/usr/bin/env python3
"""
Enhanced Pokemon Card Image Scraper for Authentication Tool
Scrapes Pokemon card images with detailed metadata for verification purposes
"""

import requests
from bs4 import BeautifulSoup
import os
import time
import re
from urllib.parse import urljoin, urlparse
import json
from pathlib import Path
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
import threading
from tqdm import tqdm
import csv

# Setup logging
logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

class EnhancedPokemonCardScraper:
    def __init__(self, base_url="https://pkmncards.com/sets/", download_dir="pokemon_cards"):
        self.base_url = base_url
        self.download_dir = Path(download_dir)
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })
        
        # Create directories
        self.download_dir.mkdir(exist_ok=True)
        (self.download_dir / "images").mkdir(exist_ok=True)
        (self.download_dir / "metadata").mkdir(exist_ok=True)
        
        # Track downloaded cards and metadata
        self.downloaded_cards = []
        self.failed_downloads = []
        
        # Thread lock for thread-safe operations
        self.lock = threading.Lock()
        
        # Progress tracking
        self.total_cards_expected = 0
        self.progress_bar = None
        
        # ID counter for unique card IDs
        self.current_id = 1
        
    def get_page_content(self, url, retries=3):
        """Get page content with retry logic"""
        for attempt in range(retries):
            try:
                response = self.session.get(url, timeout=30)
                response.raise_for_status()
                return response
            except requests.RequestException as e:
                logger.warning(f"Attempt {attempt + 1} failed for {url}: {e}")
                if attempt < retries - 1:
                    time.sleep(2 ** attempt)  # Exponential backoff
                else:
                    logger.error(f"Failed to get {url} after {retries} attempts")
                    return None
                    
    def extract_set_links(self):
        """Extract all set links from the main page"""
        logger.info("Extracting set links from main page...")
        
        response = self.get_page_content(self.base_url)
        if not response:
            return []
            
        soup = BeautifulSoup(response.content, 'html.parser')
        set_links = []
        
        # Find all links in the sets sections
        for link in soup.find_all('a', href=True):
            href = link.get('href')
            text = link.get_text().strip()
            
            # Filter for set links
            if (href and href.startswith('https://pkmncards.com/set/') and 
                text and '(' in text and ')' in text):
                set_links.append({
                    'url': href,
                    'name': text,
                    'code': self.extract_set_code(text)
                })
        
        # Remove duplicates
        unique_links = []
        seen_urls = set()
        for link in set_links:
            if link['url'] not in seen_urls:
                unique_links.append(link)
                seen_urls.add(link['url'])
                
        logger.info(f"Found {len(unique_links)} unique set links")
        return unique_links
    
    def extract_set_code(self, set_name):
        """Extract set code from set name"""
        match = re.search(r'\(([^)]+)\)$', set_name.strip())
        if match:
            return match.group(1)
        return "UNKNOWN"
    
    def get_card_detailed_info(self, card_page_url):
        """Scrape detailed card information from individual card page"""
        response = self.get_page_content(card_page_url)
        if not response:
            return {}
            
        soup = BeautifulSoup(response.content, 'html.parser')
        
        details = {}
        
        try:
            # Look for card details in various possible locations
            # This might need adjustment based on the actual site structure
            
            # Try to find language information
            language_elem = soup.find(text=re.compile(r'Language:', re.I))
            if language_elem:
                details['language'] = language_elem.find_next().get_text().strip()
            else:
                details['language'] = 'English'  # Default
            
            # Try to find type information
            type_elem = soup.find(text=re.compile(r'Type:', re.I))
            if type_elem:
                details['type'] = type_elem.find_next().get_text().strip()
            else:
                # Try alternative selectors
                type_spans = soup.find_all('span', class_=re.compile(r'type', re.I))
                if type_spans:
                    details['type'] = type_spans[0].get_text().strip()
                else:
                    details['type'] = 'Unknown'
            
            # Try to find rarity information
            rarity_elem = soup.find(text=re.compile(r'Rarity:', re.I))
            if rarity_elem:
                details['rarity'] = rarity_elem.find_next().get_text().strip()
            else:
                # Look for rarity symbols or classes
                rarity_symbols = soup.find_all(['span', 'div'], class_=re.compile(r'rarity', re.I))
                if rarity_symbols:
                    details['rarity'] = rarity_symbols[0].get_text().strip()
                else:
                    details['rarity'] = 'Unknown'
            
            # Try to find holo type information
            holo_elem = soup.find(text=re.compile(r'Holo|Foil|Finish:', re.I))
            if holo_elem:
                details['holo_type'] = holo_elem.find_next().get_text().strip()
            else:
                # Check for holo indicators in class names or text
                holo_indicators = soup.find_all(text=re.compile(r'holo|foil|reverse|holographic', re.I))
                if holo_indicators:
                    details['holo_type'] = 'Holographic'
                else:
                    details['holo_type'] = 'Non-Holo'
            
        except Exception as e:
            logger.debug(f"Error extracting detailed info: {e}")
        
        return details
    
    def get_card_images_from_set(self, set_url, set_info):
        """Extract all card images from a specific set page"""
        logger.info(f"Scraping cards from set: {set_info['name']}")
        
        response = self.get_page_content(set_url)
        if not response:
            return []
            
        soup = BeautifulSoup(response.content, 'html.parser')
        cards = []
        
        # Find all card articles
        card_articles = soup.find_all('article', class_='type-pkmn_card entry')
        
        for article in card_articles:
            try:
                # Find the card image link
                card_link = article.find('a', class_='card-image-link')
                if not card_link:
                    continue
                    
                # Extract card details
                card_title = card_link.get('title', '')
                card_page_url = card_link.get('href', '')
                
                # Find the image
                img_tag = card_link.find('img', class_='card-image')
                if not img_tag:
                    continue
                    
                img_url = img_tag.get('src', '')
                if not img_url:
                    continue
                
                # Parse basic info from title
                pokemon_name, card_number = self.parse_card_title(card_title)
                
                # Get detailed information (optional, can be slow)
                # detailed_info = self.get_card_detailed_info(card_page_url)
                detailed_info = {
                    'language': 'English',
                    'type': self.extract_type_from_title(card_title),
                    'rarity': 'Unknown',
                    'holo_type': 'Non-Holo'
                }
                
                # Generate unique ID
                with self.lock:
                    card_id = f"{self.current_id:03d}"
                    self.current_id += 1
                
                card_info = {
                    'id': card_id,
                    'pokemon_name': pokemon_name,
                    'card_title': card_title,
                    'card_number': card_number,
                    'set_name': set_info['name'],
                    'set_code': set_info['code'],
                    'set_number': card_number,  # Using card_number as set_number
                    'language': detailed_info.get('language', 'English'),
                    'type': detailed_info.get('type', 'Unknown'),
                    'rarity': detailed_info.get('rarity', 'Unknown'),
                    'holo_type': detailed_info.get('holo_type', 'Non-Holo'),
                    'image_url': img_url,
                    'card_page_url': card_page_url
                }
                
                cards.append(card_info)
                
            except Exception as e:
                logger.warning(f"Error processing card in {set_info['name']}: {e}")
                continue
        
        logger.info(f"Found {len(cards)} cards in {set_info['name']}")
        return cards
    
    def extract_type_from_title(self, title):
        """Extract Pokemon type from title or card name"""
        # Common Pokemon types
        types = ['Grass', 'Fire', 'Water', 'Lightning', 'Psychic', 'Fighting', 
                'Darkness', 'Metal', 'Fairy', 'Dragon', 'Colorless', 'Trainer', 'Energy']
        
        for ptype in types:
            if ptype.lower() in title.lower():
                return ptype
        return 'Unknown'
    
    def parse_card_title(self, title):
        """Parse card title to extract Pokemon name and card number"""
        # Example: "Deoxys · POP Series 4 (P4) #2"
        parts = title.split('·')
        pokemon_name = parts[0].strip() if parts else "Unknown"
        
        # Extract card number (after #)
        card_number = "001"
        number_match = re.search(r'#(\w+)', title)
        if number_match:
            # Pad with zeros to make it 3 digits
            card_number = f"{number_match.group(1).zfill(3)}"
            
        # Clean pokemon name
        pokemon_name = re.sub(r'[^\w\s-]', '', pokemon_name).strip()
        
        return pokemon_name, card_number
    
    def create_set_folder(self, set_name):
        """Create and return a safe folder name for the set"""
        # Remove special characters and limit length
        safe_set_name = re.sub(r'[^\w\s-]', '', set_name).replace(' ', '_')
        safe_set_name = safe_set_name[:50]  # Limit folder name length
        
        # Create the folder path
        set_folder = self.download_dir / "images" / safe_set_name
        set_folder.mkdir(exist_ok=True)
        
        return set_folder, safe_set_name
    
    def create_filename(self, card_info):
        """Create filename in format: 001_Snivy_001_086.png"""
        safe_pokemon_name = re.sub(r'[^\w\s-]', '', card_info['pokemon_name']).replace(' ', '_')
        
        # Format: ID_CardName_SetNumber_TotalInSet.png
        # For now, using card_number for both set_number and total
        filename = f"{card_info['id']}_{safe_pokemon_name}_{card_info['card_number']}_086.png"
        
        return filename
    
    def download_image(self, card_info):
        """Download a single card image with your naming convention, organized by set"""
        try:
            img_url = card_info['image_url']
            response = self.get_page_content(img_url)
            
            if not response:
                self.failed_downloads.append(card_info)
                return False
            
            # Create set folder
            set_folder, safe_set_name = self.create_set_folder(card_info['set_name'])
            
            # Create filename using your format
            filename = self.create_filename(card_info)
            
            # Full file path in the set folder
            filepath = set_folder / filename
            
            # Handle duplicate filenames within the set folder
            counter = 1
            original_filepath = filepath
            while filepath.exists():
                name_part = original_filepath.stem
                extension = original_filepath.suffix
                filepath = original_filepath.parent / f"{name_part}_{counter}{extension}"
                counter += 1
            
            # Save image
            with open(filepath, 'wb') as f:
                f.write(response.content)
            
            # Update card info with local path and image URL for spreadsheet
            relative_path = filepath.relative_to(self.download_dir)
            card_info['local_path'] = str(relative_path)
            card_info['filename'] = filepath.name
            card_info['set_folder'] = safe_set_name
            card_info['image_url_for_spreadsheet'] = f"{safe_set_name}/{filepath.name}"  # Include folder in path
            
            # Thread-safe append
            with self.lock:
                self.downloaded_cards.append(card_info)
                if self.progress_bar:
                    self.progress_bar.update(1)
                    self.progress_bar.set_postfix({
                        'Current': card_info['pokemon_name'][:20],
                        'Set': safe_set_name[:15],
                        'Downloaded': len(self.downloaded_cards),
                        'Failed': len(self.failed_downloads)
                    })
            
            logger.debug(f"Downloaded: {safe_set_name}/{filename}")
            return True
            
        except Exception as e:
            logger.error(f"Error downloading {card_info.get('card_title', 'Unknown')}: {e}")
            
            with self.lock:
                self.failed_downloads.append(card_info)
                if self.progress_bar:
                    self.progress_bar.update(1)
                    self.progress_bar.set_postfix({
                        'Current': 'FAILED',
                        'Downloaded': len(self.downloaded_cards),
                        'Failed': len(self.failed_downloads)
                    })
            return False
    
    def save_metadata(self):
        """Save metadata including CSV for Google Sheets import"""
        metadata = {
            'total_cards': len(self.downloaded_cards),
            'total_failed': len(self.failed_downloads),
            'cards': self.downloaded_cards,
            'failed_downloads': self.failed_downloads
        }
        
        # Save as JSON
        with open(self.download_dir / "metadata" / "cards_metadata.json", 'w') as f:
            json.dump(metadata, f, indent=2)
        
        # Create CSV for Google Sheets import
        csv_path = self.download_dir / "metadata" / "cards_for_spreadsheet.csv"
        with open(csv_path, 'w', newline='', encoding='utf-8') as f:
            if self.downloaded_cards:
                fieldnames = ['id', 'card_name', 'set_name', 'set_number', 'language', 'type', 'rarity', 'holo_type', 'image_url', 'folder_path']
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                
                writer.writeheader()
                for card in self.downloaded_cards:
                    writer.writerow({
                        'id': card['id'],
                        'card_name': card['pokemon_name'],
                        'set_name': card['set_name'],
                        'set_number': card['set_number'],
                        'language': card['language'],
                        'type': card['type'],
                        'rarity': card['rarity'],
                        'holo_type': card['holo_type'],
                        'image_url': card['image_url_for_spreadsheet'],
                        'folder_path': card.get('set_folder', 'Unknown')
                    })
        
        # Create summary with set breakdown
        with open(self.download_dir / "metadata" / "download_summary.txt", 'w') as f:
            f.write(f"Pokemon Card Download Summary\n")
            f.write(f"============================\n\n")
            f.write(f"Total cards downloaded: {len(self.downloaded_cards)}\n")
            f.write(f"Total failed downloads: {len(self.failed_downloads)}\n")
            
            # Group by set
            sets = {}
            for card in self.downloaded_cards:
                set_name = card['set_name']
                if set_name not in sets:
                    sets[set_name] = 0
                sets[set_name] += 1
            
            f.write(f"Total sets: {len(sets)}\n")
            f.write(f"Average cards per set: {len(self.downloaded_cards)/len(sets):.1f}\n\n")
            
            f.write("Cards by Set (with folder names):\n")
            f.write("=" * 50 + "\n")
            for set_name, count in sorted(sets.items()):
                safe_folder_name = re.sub(r'[^\w\s-]', '', set_name).replace(' ', '_')[:50]
                f.write(f"{set_name}\n")
                f.write(f"  Folder: {safe_folder_name}\n")
                f.write(f"  Cards: {count}\n\n")
        
        logger.info(f"CSV for spreadsheet saved: {csv_path}")
        logger.info(f"Metadata saved. Total cards: {len(self.downloaded_cards)}")
        
        # Print folder structure info
        if self.downloaded_cards:
            sets_count = len(set([card['set_name'] for card in self.downloaded_cards]))
            print(f"📁 Created {sets_count} set folders in {self.download_dir}/images/")
        
        return csv_path
    
    def download_cards_parallel(self, cards, max_workers=5):
        """Download multiple cards in parallel"""
        with ThreadPoolExecutor(max_workers=max_workers) as executor:
            future_to_card = {executor.submit(self.download_image, card): card for card in cards}
            
            for future in as_completed(future_to_card):
                card = future_to_card[future]
                try:
                    success = future.result()
                except Exception as e:
                    logger.error(f"Thread error downloading {card.get('card_title', 'Unknown')}: {e}")
                    with self.lock:
                        self.failed_downloads.append(card)
    
    def preview_folder_structure(self, limit_sets=None):
        """Preview what folders will be created"""
        print("📁 Previewing folder structure...")
        
        set_links = self.extract_set_links()
        if limit_sets:
            set_links = set_links[:limit_sets]
            
        print(f"\nWill create {len(set_links)} set folders:")
        print("=" * 50)
        
        for i, set_info in enumerate(set_links, 1):
            safe_name = re.sub(r'[^\w\s-]', '', set_info['name']).replace(' ', '_')[:50]
            print(f"{i:3d}. {set_info['name']}")
            print(f"     → images/{safe_name}/")
            
        print(f"\nBase directory: {self.download_dir}/")
        print("=" * 50)
    
    def scrape_all_cards(self, delay=0.1, parallel=False, max_workers=5, skip_count=False, limit_sets=None, preview_only=False):
        """Main method to scrape all cards from all sets"""
        logger.info("🚀 Starting enhanced Pokemon card scraping...")
        
        # Preview mode - just show what folders will be created
        if preview_only:
            self.preview_folder_structure(limit_sets)
            return
        
        # Get set links
        set_links = self.extract_set_links()
        if not set_links:
            logger.error("No set links found!")
            return
        
        # Limit sets for testing if specified
        if limit_sets:
            set_links = set_links[:limit_sets]
            logger.info(f"Limited to first {limit_sets} sets for testing")
            
        # Show what folders will be created
        print(f"📁 Will create folders for {len(set_links)} sets")
        
        # Initialize progress tracking
        if not skip_count:
            # Count total cards (optional)
            self.total_cards_expected = sum([50 for _ in set_links])  # Rough estimate
        
        try:
            # Download cards from each set
            for i, set_info in enumerate(set_links, 1):
                logger.info(f"📦 Processing set {i}/{len(set_links)}: {set_info['name']}")
                
                # Get cards from this set
                cards = self.get_card_images_from_set(set_info['url'], set_info)
                
                if not cards:
                    logger.warning(f"No cards found in {set_info['name']}")
                    continue
                
                if parallel and len(cards) > 1:
                    logger.info(f"⚡ Downloading {len(cards)} cards in parallel...")
                    self.download_cards_parallel(cards, max_workers)
                    time.sleep(delay * 5)
                else:
                    for card in cards:
                        self.download_image(card)
                        time.sleep(delay)
                
                # Save progress after each set
                self.save_metadata()
                logger.info(f"✅ Set completed: {set_info['name']} - "
                           f"{len(cards)} cards found, "
                           f"{len(self.downloaded_cards)} total downloaded")
                
                time.sleep(delay * 2)
        
        except Exception as e:
            logger.error(f"Error during scraping: {e}")
        finally:
            # Final save
            self.save_metadata()
        
        # Final summary
        print(f"\n🎉 SCRAPING COMPLETED!")
        print(f"   Downloaded: {len(self.downloaded_cards):,} cards")
        print(f"   Failed: {len(self.failed_downloads):,} cards")
        
        if self.downloaded_cards:
            unique_sets = len(set([card['set_name'] for card in self.downloaded_cards]))
            print(f"   Sets: {unique_sets} folders created")
        
        print(f"   CSV file: {self.download_dir}/metadata/cards_for_spreadsheet.csv")
        print(f"   Images: {self.download_dir}/images/ (organized by set folders)")
        print(f"   Summary: {self.download_dir}/metadata/download_summary.txt")


def main():
    import argparse
    
    parser = argparse.ArgumentParser(description="Enhanced Pokemon Card Scraper for Authentication Tool")
    parser.add_argument("--delay", type=float, default=0.1, help="Delay between downloads")
    parser.add_argument("--parallel", action="store_true", help="Use parallel downloading")
    parser.add_argument("--workers", type=int, default=5, help="Number of parallel workers")
    parser.add_argument("--fast", action="store_true", help="Fast mode preset")
    parser.add_argument("--test", type=int, help="Test mode: limit to N sets")
    parser.add_argument("--preview", action="store_true", help="Preview folder structure without downloading")
    
    args = parser.parse_args()
    
    if args.fast:
        args.parallel = True
        args.delay = 0.05
        args.workers = 8
        print("🚀 Fast mode enabled")
    
    scraper = EnhancedPokemonCardScraper()
    
    if args.preview:
        scraper.preview_folder_structure(args.test)
        return
    
    print(f"⚙️  Configuration:")
    print(f"   Delay: {args.delay}s")
    print(f"   Parallel: {'Yes' if args.parallel else 'No'}")
    if args.parallel:
        print(f"   Workers: {args.workers}")
    if args.test:
        print(f"   Test mode: {args.test} sets only")
    print()
    
    try:
        scraper.scrape_all_cards(
            delay=args.delay,
            parallel=args.parallel,
            max_workers=args.workers,
            skip_count=True,
            limit_sets=args.test,
            preview_only=args.preview
        )
    except KeyboardInterrupt:
        logger.info("Scraping interrupted by user")
        scraper.save_metadata()


if __name__ == "__main__":
    main()