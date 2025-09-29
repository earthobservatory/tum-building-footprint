import requests
import geopandas as gpd
import json
import time
from pathlib import Path
from typing import List, Tuple

def create_bbox_tiles(min_lon, min_lat, max_lon, max_lat, tile_size=0.1):
    """
    Split a large bounding box into smaller tiles
    
    Args:
        min_lon, min_lat, max_lon, max_lat: Bounding box coordinates
        tile_size: Size of each tile in degrees (default 0.1 ≈ 11km)
    
    Returns:
        List of (min_lon, min_lat, max_lon, max_lat) tuples
    """
    tiles = []
    
    lon = min_lon
    while lon < max_lon:
        lat = min_lat
        while lat < max_lat:
            tile_max_lon = min(lon + tile_size, max_lon)
            tile_max_lat = min(lat + tile_size, max_lat)
            
            tiles.append((lon, lat, tile_max_lon, tile_max_lat))
            lat += tile_size
        lon += tile_size
    
    print(f"Created {len(tiles)} tiles of approximately {tile_size}° ({tile_size * 111:.1f}km) each")
    return tiles

def fetch_wfs_tile(base_url, bbox, tile_id):
    """
    Fetch GeoJSON data for a single tile
    
    Args:
        base_url (str): Base WFS URL without bbox parameter
        bbox (tuple): (min_lon, min_lat, max_lon, max_lat)
        tile_id (int): Tile identifier for logging
    
    Returns:
        dict: GeoJSON data or None if failed
    """
    min_lon, min_lat, max_lon, max_lat = bbox
    bbox_str = f"{min_lon},{min_lat},{max_lon},{max_lat},EPSG:4326"
    
    url = f"{base_url}&bbox={bbox_str}"
    
    try:
        print(f"Fetching tile {tile_id}: bbox({min_lon:.3f}, {min_lat:.3f}, {max_lon:.3f}, {max_lat:.3f})")
        response = requests.get(url, timeout=60)
        response.raise_for_status()
        
        geojson_data = response.json()
        feature_count = len(geojson_data.get('features', []))
        print(f"  → {feature_count} features retrieved")
        
        return geojson_data if feature_count > 0 else None
    
    except requests.exceptions.RequestException as e:
        print(f"  → Error fetching tile {tile_id}: {e}")
        return None
    except json.JSONDecodeError as e:
        print(f"  → Error parsing JSON for tile {tile_id}: {e}")
        return None

def merge_geojson_features(geojson_list):
    """
    Merge multiple GeoJSON objects into one
    
    Args:
        geojson_list (List[dict]): List of GeoJSON objects
    
    Returns:
        dict: Merged GeoJSON object
    """
    if not geojson_list:
        return {"type": "FeatureCollection", "features": []}
    
    merged_features = []
    for geojson in geojson_list:
        if geojson and 'features' in geojson:
            merged_features.extend(geojson['features'])
    
    # Use the CRS from the first valid GeoJSON
    crs = None
    for geojson in geojson_list:
        if geojson and 'crs' in geojson:
            crs = geojson['crs']
            break
    
    merged = {
        "type": "FeatureCollection",
        "features": merged_features
    }
    
    if crs:
        merged['crs'] = crs
    
    return merged

def fetch_wfs_data_tiled(base_url, bbox, tile_size=0.1, delay=1.0):
    """
    Fetch GeoJSON data using tiled approach
    
    Args:
        base_url (str): Base WFS URL
        bbox (tuple): Overall bounding box (min_lon, min_lat, max_lon, max_lat)
        tile_size (float): Size of each tile in degrees
        delay (float): Delay between requests in seconds
    
    Returns:
        dict: Merged GeoJSON data
    """
    min_lon, min_lat, max_lon, max_lat = bbox
    tiles = create_bbox_tiles(min_lon, min_lat, max_lon, max_lat, tile_size)
    
    successful_tiles = []
    failed_count = 0
    
    for i, tile_bbox in enumerate(tiles, 1):
        geojson_data = fetch_wfs_tile(base_url, tile_bbox, i)
        
        if geojson_data:
            successful_tiles.append(geojson_data)
        else:
            failed_count += 1
        
        # Add delay between requests to be respectful to the server
        if i < len(tiles):
            time.sleep(delay)
    
    print(f"\nTiling summary:")
    print(f"- Total tiles: {len(tiles)}")
    print(f"- Successful: {len(successful_tiles)}")
    print(f"- Failed: {failed_count}")
    
    # Merge all successful tiles
    merged_geojson = merge_geojson_features(successful_tiles)
    total_features = len(merged_geojson.get('features', []))
    print(f"- Total features collected: {total_features}")
    
    return merged_geojson

def geojson_to_shapefile(geojson_data, output_shapefile):
    """
    Convert GeoJSON data to shapefile with proper 3D building handling
    
    Args:
        geojson_data (dict): GeoJSON data
        output_shapefile (str): Output shapefile path (without .shp extension)
    """
    try:
        if not geojson_data['features']:
            print("No features to convert")
            return None
        
        # Create GeoDataFrame from GeoJSON
        gdf = gpd.GeoDataFrame.from_features(geojson_data['features'])
        
        # Set coordinate reference system (EPSG:4326 for WGS84)
        gdf.crs = "EPSG:4326"
        
        print(f"GeoDataFrame created with {len(gdf)} features")
        print(f"Columns: {list(gdf.columns)}")
        print(f"Geometry types: {gdf.geom_type.value_counts().to_dict()}")
        
        # Check for geometry issues
        invalid_geoms = gdf[~gdf.geometry.is_valid]
        if len(invalid_geoms) > 0:
            print(f"Found {len(invalid_geoms)} invalid geometries - attempting to fix...")
            gdf['geometry'] = gdf.geometry.buffer(0)  # Fix invalid geometries
        
        # Check geometry complexity
        print("\nGeometry analysis:")
        for geom_type, count in gdf.geom_type.value_counts().items():
            print(f"- {geom_type}: {count} features")
        
        # Sample some geometries to understand structure
        print(f"\nSample geometry info:")
        for i in range(min(3, len(gdf))):
            geom = gdf.iloc[i].geometry
            if hasattr(geom, 'geoms'):  # MultiPolygon
                print(f"Feature {i}: MultiPolygon with {len(geom.geoms)} parts")
                for j, part in enumerate(geom.geoms):
                    if hasattr(part, 'exterior'):
                        print(f"  Part {j}: {len(part.exterior.coords)} exterior points")
            elif hasattr(geom, 'exterior'):  # Polygon
                print(f"Feature {i}: Polygon with {len(geom.exterior.coords)} exterior points")
        
        # Save as shapefile with explicit geometry type
        output_path = f"{output_shapefile}.shp"
        gdf.to_file(output_path, driver='ESRI Shapefile')
        print(f"Shapefile saved to: {output_path}")
        
        # Also save as GeoPackage (better for complex geometries)
        gpkg_path = f"{output_shapefile}.gpkg"
        gdf.to_file(gpkg_path, driver='GPKG')
        print(f"GeoPackage saved to: {gpkg_path}")
        
        return gdf
    
    except Exception as e:
        print(f"Error converting to shapefile: {e}")
        import traceback
        traceback.print_exc()
        return None



def main():
    # Configuration
    tile_size = 0.1  # degrees (~5.5km tiles) - adjust based on data density
    request_delay = 0.5  # seconds between requests
    
    # Original bounding box: Myanmar region
    bbox = (95.339, 17.624, 97.178, 23.352)  # (min_lon, min_lat, max_lon, max_lat)
    
    # Base WFS URL (without bbox parameter)
    base_wfs_url = ("http://tubvsig-so2sat-vm1.srv.mwn.de/geoserver/wfs?"
                    "service=WFS&version=2.0.0&request=GetFeature&"
                    "typeName=global3D:lod1_global&"
                    "outputFormat=application/json")
                    # "srsName=EPSG:4326")
    
    # Output files
    output_dir = Path("output")
    output_dir.mkdir(exist_ok=True)
    
    geojson_file = output_dir / "lod1_global_tiled.geojson"
    shapefile_base = output_dir / "lod1_global_tiled"
    
    print("WFS to Shapefile Converter with Tiling")
    print("=" * 50)
    print(f"Bounding box: {bbox}")
    print(f"Tile size: {tile_size}° (~{tile_size * 111:.1f}km)")
    print(f"Request delay: {request_delay}s")
    print()
    
    # Fetch GeoJSON data using tiled approach
    print("Starting tiled data retrieval...")
    geojson_data = fetch_wfs_data_tiled(base_wfs_url, bbox, tile_size, request_delay)
    
    if not geojson_data.get('features'):
        print("No data retrieved. Exiting.")
        return
    
    # Save merged GeoJSON
    with open(geojson_file, 'w') as f:
        json.dump(geojson_data, f, indent=2)
        print(f"Merged GeoJSON saved to: {geojson_file}")
        # geojson_data = json.load(f)
        
    # Convert to shapefile
    print("\nConverting to shapefile...")
    gdf = geojson_to_shapefile(geojson_data, shapefile_base)
    
    if gdf is not None:
        print("\nConversion completed successfully!")
        print(f"Files created in '{output_dir}' directory:")
        print(f"- {geojson_file.name} (merged GeoJSON)")
        print(f"- {shapefile_base.name}.shp (and associated files)")
        
        # Print some statistics
        if len(gdf) > 0:
            print(f"\nDataset statistics:")
            print(f"- Total features: {len(gdf)}")
            print(f"- Bounding box: {gdf.total_bounds}")
            if 'height' in gdf.columns:
                print(f"- Height range: {gdf['height'].min():.1f} - {gdf['height'].max():.1f}")
    else:
        print("Conversion failed.")

if __name__ == "__main__":
    # Required packages
    required_packages = ["requests", "geopandas", "fiona"]
    print("Required packages:", ", ".join(required_packages))
    print("Install with: pip install", " ".join(required_packages))
    print("-" * 50)
    
    main()