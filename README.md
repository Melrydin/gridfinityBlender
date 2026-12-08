# Gridfinity Generator for Blender

<div align="center">

A powerful Blender addon for procedurally generating precise, modular, and customizable Gridfinity storage components with advanced geometry merging and boolean operations for exact drawer fitting.

[Features](#features) • [Installation](#installation) • [Usage](#usage) • [Releases](https://github.com/Melrydin/gridfinityBlender/releases) • [License](#license)

</div>

## Overview

This addon streamlines the creation of professional-grade Gridfinity storage components directly within Blender. Whether you're designing custom organizers, fitting components into existing drawers, or batch-exporting for 3D printing, this tool provides precise control and automated workflows.

**Key Capabilities:**
- 🎨 Procedural component generation with adjustable parameters
- 📏 Millimeter-precise dimensions for perfect drawer fits
- 🔄 Smart boolean operations for seamless geometry merging
- 📦 Batch STL export in millimeters, one file per printable piece
- 🔌 Supports Blender 4.5 and newer

## Origin and Source

The Gridfinity organizational system was invented by Zack Freedman. Discover more about the system and find additional designs on his [Thangs profile](https://thangs.com/designer/ZackFreedman).

## Features

### 🎯 Configuration & Customization

#### Dimension Settings
- **Grid Size:** Define the exact number of 42mm base units in X and Y directions
- **Height Units:** Choose between official 7mm Gridfinity units or custom millimeter values
- **Bin Parameters:** Customize total bin height and wall thickness (in millimeters)
- **Drawer Constraints:** Specify maximum drawer dimensions for precise fitting
- **Regenerate Quickly:** Adjust parameters and click a generate button again to create a new part

### 🏗️ Gridfinity Components

#### Complete Generation Modes
- **Baseplate + Hollow Bin:** Standard baseplate and hollow storage bin, generated together at the same origin as two objects and exported together as one STL file
- **Baseplate + Solid Bin:** Baseplate and solid block (includes stacking rim), generated together at the same origin as two objects and exported together as one STL file
- **Optional Stacking Profiles:** Add standardized stacking profiles to bins and lids for seamless component stacking
- **Optional Label Tabs:** Level tabs span the full inside width of each compartment
- **Finger Scoop** adds a ramp from the midpoint of each compartment to its rear rim. The front half stays flat for storage.
- **Compartments X** and **Compartments Y** divide a hollow bin into equally sized compartments. A setting of 1 in both directions produces a single cavity. Dividers use the configured wall thickness.
- **Stackable Baseplates:** Add a 4.75 mm Gridfinity foot underside (0.25 mm clearance per side) so a baseplate seats into a stacking lip array or a socketed Gridfinity baseplate below. The flat-topped baseplate from **Create Baseplate** has no sockets, so it cannot receive another stackable baseplate
- **Solid Baseplate Infill:** Fills the grooves and junction holes between neighboring cells. A single cell is unchanged. With **Stackable Baseplate** on, only the upper tier is filled; the underside keeps individual feet so it still seats

#### Drawer Fit Mode
The intelligent fitting system automatically:
- Calculates maximum integer grid units fitting within drawer constraints
- Generates perfectly aligned baseplates
- Uses precise boolean intersection to cut edges to exact millimeter limits
- Preserves unit integrity and origin points

#### Lid Generation
- **Fitted Lid Creator:** Generate precision-fit lids with inner alignment plugs for secure seating
- **Lid Stacking Profiles:** Optional profiles on lid tops for stacking bins on top of closed containers
- **Adjustable Tolerance:** Fine-tune fit tolerance for different printer calibrations
- **Customizable Thickness:** Set lid thickness to match your design requirements

#### Standalone Components
- **Baseplate Only:** Flat array at standard 4.75mm height; **Stackable Baseplate** adds an underside (9.5 mm total) and **Solid Baseplate Infill** fills between cells
- **Stacking Lip Array:** Procedurally generated stacking profiles with optimized topology
- **Hollow Bin Only:** Raw bin walls and inner bottom bevel (baseplate-free)
- **Solid Bin Only:** Solid block with stacking rim (baseplate-free)

### 📤 Export Utilities

#### Intelligent Batch Export
- **One-Click STL Export:** Export all generated objects simultaneously
- **One File per Piece:** Every visible object becomes its own STL in millimeters. A baseplate and the bin created with it by **Baseplate + Hollow/Solid Bin** are exported together as one STL; when they are split for the print bed, each box part is exported together with the baseplate part under it. Bins and lids are always separate files
- **Visible Objects Only:** Hidden Gridfinity objects are skipped
- **Auto Naming:** Descriptive filenames generated without manual input
- **API Compatibility:** Uses Blender's native STL exporter (`bpy.ops.wm.stl_export`, Blender 4.5+)

## Installation

### Method 1: From GitHub (Recommended)
1. Download the latest release as a `.zip` file from the [Releases page](https://github.com/Melrydin/gridfinityBlender/releases)
2. In Blender, navigate to **Edit → Preferences → Add-ons**
3. Click **Install** and select the downloaded ZIP file
4. Search for "Gridfinity" and enable the addon by checking the box
5. The Gridfinity panel will appear in the 3D Viewport sidebar

### Method 2: From Source
1. Clone the repository or download as ZIP
2. Extract to your Blender addons folder:
   - **Windows:** `%APPDATA%\Blender Foundation\Blender\<version>\scripts\addons`
   - **macOS:** `~/Library/Application Support/Blender/<version>/scripts/addons`
   - **Linux:** `~/.config/blender/<version>/scripts/addons`
3. Restart Blender and enable the addon in Preferences

## Usage

### Getting Started

1. **Open the Panel**
   - Open the 3D Viewport in Blender
   - Press `N` to toggle the sidebar
   - Navigate to the **Gridfinity** tab

2. **Set Your Dimensions**
   - Enter **Width X** and **Depth Y** under **Grid Settings** (number of 42mm units, 1 to 50)
   - Enter the usable **Print Bed X (mm)** and **Print Bed Y (mm)** dimensions (defaults to 220 × 220 mm). They apply while **Split to Fit Print Bed** is enabled.
   - Customize **Z Units** (or **Bin Height mm** with official units off) and **Wall Thickness mm**
   - Optionally set **Drawer Constraints** for fitted generation

3. **Generate Components**
   - Select your desired generation mode
   - Click the corresponding button
   - Generated objects appear in the viewport

   Baseplates that exceed the print bed are split at 42 mm grid lines and stay
   in their assembled positions in Blender. **Batch Export STL** writes each
   visible part to its own STL file in millimeters.

   **Split to Fit Print Bed** is enabled by default. Turn it off to generate
   each box or baseplate as a single mesh at its full size.

   Enable **Baseplate Dovetail Joints** under **Grid Settings** (requires **Split to Fit
   Print Bed**) to connect neighboring
   parts along their internal seams. Each two-unit span (84 mm) gets a joint,
   including a final shorter span with shared material. **Dovetail Clearance (mm)**
   controls the gap on each mating face and starts at 0.20 mm. Assemble the
   printed parts by lowering them vertically into the matching joints.

   With **Split to Fit Print Bed** enabled, oversized hollow and solid boxes also split
   automatically to fit **Print Bed X** and **Print Bed Y**. Their parts include dovetails at the cut seams and export
   as individual STL files in millimeters. The same clearance setting applies.

   A box created together with its baseplate (**Baseplate + Hollow/Solid Bin**) is cut at the
   same 42 mm grid lines as the baseplate, and each box part is exported together with the
   baseplate part under it as one STL that fits the print bed.

### Workflow Examples

#### Generating a Stackable Grid System
1. Create the lower layer as a **Stacking Lip Array** or **Generate Fitted Grid** (these have sockets)
2. Enable **Stackable Baseplate** and create the upper layer
3. The upper layer's underside feet seat into the sockets of the lower layer
4. Export all components and stack after printing

#### Creating Bins with Labels
1. Set grid dimensions and customize height
2. Enable **Add Label Tab** to add a full-width tab at the front of each compartment
   - In a divided bin, enter shared **Default Text** or select a **Column** and **Row** to enter **Compartment Text**.
3. Generate your bins
4. After printing, apply adhesive labels to the tabs
5. Labels won't interfere with insertion/removal

#### Creating Fitted Lids
1. Set dimensions matching your bin grid (e.g., 4×3)
2. Adjust **Lid Thickness** and **Tolerance** as needed
3. Optional: Enable **Add Stacking Profile** to stack bins on closed lids
4. Click **Create Fitted Lid**
5. Test fit and export

#### Creating a Fitted Drawer Organizer
1. Measure your drawer: 300mm × 200mm (the fit uses width and depth only)
2. Set **Max Drawer Width X** and **Max Drawer Depth Y** to these dimensions
3. Click **Generate Fitted Grid**
4. Adjust fine details if needed
5. Export to STL with a single click

#### Batch Exporting Multiple Components
1. Generate several different Gridfinity components in your scene
2. Navigate to **Export Utilities**
3. Set the export **Folder**
4. Click **Batch Export STL**
5. All visible components are automatically named and exported, one STL per piece; a baseplate and the bin created with it share one STL

## Advanced Features

### Stacking System
- **Multi-Level Organization:** Create vertically stacked storage configurations
- **Stacking Profiles:** Both bins and lids support optional Gridfinity-standard stacking profiles
- **Stackable Baseplates:** An underside foot profile lets a baseplate seat into a socketed grid below
- **Perfect Alignment:** Automatic positioning ensures clean, stable stacking

### Labeling System
- **Built-in Label Tabs:** Optional inner tabs for adhesive label placement
- **Tab Shape:** Level tops with sloped supports underneath

### Magnet Baseplate Support
Full support for magnetic baseplate configurations enables compatible components with magnetic organizing systems.

### Geometry Optimization
- Automatic vertex merging for clean topology
- Internal wall removal for 3D printing efficiency
- Precise beveling on outer corners for manifold meshes
- Corrected normal extrusion for reliable boolean operations

## Troubleshooting

| Issue | Solution |
|-------|----------|
| Addon not appearing after install | Restart Blender completely |
| Export produces invalid STL | Ensure you run Blender 4.5 or newer |
| Generated geometry looks corrupted | Reset parameters to defaults and regenerate |
| Boolean operations fail | Increase wall thickness or check for overlapping geometry |

## License

This addon is provided under the terms specified in the [LICENSE](LICENSE) file.

## Support & Contributions

- **Report Issues:** Please use the [GitHub Issues](https://github.com/Melrydin/gridfinityBlender/issues) page
- **Feature Requests:** Share your ideas through GitHub Issues
- **Contributions:** Pull requests are welcome!

---

**Created by:** Clemens, Melrydin
**Last Updated:** May 15, 2026
**Blender Compatibility:** 4.5+ (LTS and Latest)
**Current Development Version:** 0.3.0-dev
