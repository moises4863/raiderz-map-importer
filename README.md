# RaiderZ Maps and ELU/ANI

## English

RaiderZ map importer and asset exporter for Blender 5.2 and later. The ELU and ANI readers are adapted from [Rahul Shekhawat’s Blender importer](https://github.com/rahulshekhawat/blender-elu-ani-importer). See [LICENSE](LICENSE) for the GPL terms.

### Installation

1. Download `raiderz_map_importer-1.5.2.zip` from the [v1.5.2 release](https://github.com/moises4863/raiderz-map-importer/releases/tag/v1.5.2).
2. In Blender, open **Edit → Preferences → Add-ons → Install from Disk** and select the ZIP as downloaded.
3. Enable **RaiderZ Maps and ELU/ANI**. It can be installed alongside the original ELU/ANI extension.

### Importing zones

Open **File → Import → RaiderZ Map (.zone.xml)** and select a zone file, such as `Data/Zone/Riode/Riode.zone.xml`. The importer detects the `Data` directory from the file path. If the XML has been moved, set **RaiderZ Data Folder** to your extracted `Data` directory.

The default scale is 0.01 Blender units per game unit. Repeated meshes share geometry and keep their individual transforms. The importer loads static ELU meshes, DDS terrain with any available layers, masks and normals, water meshes, and the main lights. Water materials and light intensities are approximations.

Actors marked with `<ANI />` load the matching animation when it is available. Use Blender’s timeline to play it. Lights and particles attached to an ELU node use that node’s rest position. Zone-defined water planes are also imported when their meshes are flagged to be hidden in the regular rendering pass.

The importer was tested with 76 zone files. Each zone creates an **import report** in Blender’s Text Editor showing missing or ambiguous client resources. Optional markers preserve the placement and XML definitions of unresolved references and environment helpers.

### Terrain, vegetation, and effects

- **Ritz Town** imports cells and materials from the v8 `ritz_town.rs` file, including both UV layers. When **Load Textures** is enabled, available original lightmaps are combined with the base color to approximate the game’s lighting.
- **Import Grass** reads SpeedGrass positions from v6 `.grs` files. The add-on creates two crossed planes per plant and groups them by texture.
- **SpeedTree FBX Folder** accepts meshes converted with **Spt2Fbx 1.1** from the same datadump. Download and extract `RaiderZ_SpeedTree_FBX.zip` from the release to use the 150 converted models. You can also place matching FBX files next to their `.spt` files or in an `FBX` subdirectory. Trunks, branches, fronds and leaf cards use the converted UVs, the game’s diffuse atlas, and each tree’s zone transform. When a converted mesh is missing, the importer uses the original billboard if available. Wind and real-time level-of-detail switching are pending.
- **Import Particle Effects**, with **Load Textures** enabled, loads emitters from `.effect.scene.xml`, their textures, and supported actors and lights. Play them on Blender’s timeline. **Sprites per Emitter** limits the density of animated cards. A value of 128 covers the emission values tested in the original datadump. Blender approximates blend modes, emission sampling and movement. In-game distortions and dynamic constraints may need manual adjustments.
- **Import Sky**, with **Load Textures** enabled, loads sky meshes from the environment settings. It uses the clear daytime preset when it exists and contains sky meshes. The sky, clouds and haze are imported into a **Sky** collection with emissive materials. **Sky Brightness** adjusts emission while keeping each layer’s tint. Ambient lighting and animated weather are pending. Ambient-light and occlusion volumes can be imported as optional markers.

**Login3** includes the character creation camera with the original position and orientation and an estimated focal length. It uses the game’s cloudy sky with a color adjustment and the original brazier emitters.

### FBX export

- **File → Export → RaiderZ Asset (.fbx)** exports the mesh, rig and action from the active object’s RaiderZ collection. You can also export a selection. Textures are embedded by default.
- **File → Export → Convert RaiderZ Files to FBX (.elu, .ani)** converts selected files to one FBX per file or clip. By default, files are written to an `FBX` directory next to the source files. Choose a different destination if needed, or enable **Keep Imported Objects** to keep the objects in the scene.

Set **RaiderZ Data Folder** when textures or clips are stored outside the ELU folder. For models within the datadump, the add-on attempts to locate the `Texture` directory automatically. **Load All Listed Clips** imports or converts each clip listed in an `.elu.animation.xml` file separately. **Set Timeline to Clip** updates the scene frame range and frame rate.

Skeletal and vertex clips are imported at 30 FPS. Vertex animations become shape keys. Skeletal ANI files without a matching ELU can be opened as rigs, and standalone vertex ANI files retain their animated points. Visibility data is included in the FBX, although support in the receiving application varies. Supported ELU and ANI versions match the original reader. FBX conversion covers models and animations.

## Español

Extensión de importación y exportación para Blender 5.2. Los lectores ELU y ANI están
adaptados del proyecto GPL-3.0 de [Rahul Shekhawat](https://github.com/rahulshekhawat/blender-elu-ani-importer).
Consulta `LICENSE` para las condiciones.

## Instalar

En Blender, abre **Edit → Preferences → Add-ons**. En el menú de la esquina superior
derecha, elige **Install from Disk…**, selecciona el ZIP intacto y activa **RaiderZ Maps and ELU/ANI**.

## Usar

- **File → Import → RaiderZ Map (.zone.xml)** carga el mapa y sus recursos ELU y ANI.
- **File → Export → RaiderZ Asset (.fbx)**. Con un objeto de una colección RaiderZ
  activo, exporta la colección con la malla, el rig y su acción. Puedes exportar una
  selección en su lugar. Las texturas se incrustan de forma predeterminada.
- **File → Export → Convert RaiderZ Files to FBX (.elu, .ani)**. Elige los archivos
  de origen y pulsa **Convert to FBX** en el selector. De forma predeterminada escribe
  un FBX por archivo o clip en la carpeta `FBX` junto a los archivos de origen. Puedes
  elegir otro destino y marcar **Keep Imported Objects** para conservarlos en la escena.

**RaiderZ Data Folder** indica una ruta como `D:\datadump1\Data` cuando las texturas
o los clips estén fuera del directorio del ELU. Si el modelo está dentro del datadump,
la extensión intenta detectar la carpeta `Texture`. Para archivos con
`.elu.animation.xml`, **Load All Listed Clips** importa o convierte cada clip listado
por separado. El ajuste **Set Timeline to Clip** adapta el rango y los FPS de la escena.

Los clips esqueléticos y los clips de vértices usan 30 FPS. Los segundos se convierten
en shape keys. Los ANI esqueléticos sin ELU asociado se abren como rig y los ANI de
vértices sin ELU conservan los puntos animados. Los datos de visibilidad se incluyen
en el FBX, aunque la importación de ese canal depende del programa que lo lea.

La extensión usa las versiones ELU y ANI que admite el lector original. Los efectos
de escena y las partículas del motor de RaiderZ quedan fuera de la conversión FBX.


## Importar zonas

Instala y activa **RaiderZ Maps and ELU/ANI** desde el ZIP. Puede convivir con
la extensión original. En **File → Import → RaiderZ Map (.zone.xml)** abre
un archivo de zona, por ejemplo:
D:\datadump1\Data\Zone\Riode\Riode.zone.xml.
La carpeta Data se detecta desde esa ruta. Si copiaste el XML a otra carpeta,
selecciona el Data extraído en **RaiderZ Data Folder**.

La escala predeterminada es 0,01 por unidad del juego. Las mallas repetidas
comparten geometría, pero cada objeto tiene su propia transformación. Se
importan los ELU estáticos, los terrenos DDS con capas, máscaras y normales disponibles,
las mallas de agua y las luces principales. El material de agua y la
intensidad de las luces son aproximaciones. Las animaciones se pueden abrir
con la opción ELU/ANI de la extensión.

Cada zona crea un texto **import report** que se abre en el editor de texto
de Blender. Los marcadores opcionales preservan la colocación y la definición
XML de las referencias pendientes y del entorno. El informe identifica los
archivos del cliente que faltan o tienen nombres ambiguos.

Los actores marcados con `<ANI />` en la escena cargan la animación del mismo
nombre cuando está en el datadump. Activa la reproducción en la línea de
tiempo para verla. Las luces y partículas con un nodo de anclaje usan la
posición de reposo de ese nodo en el ELU. Los planos de agua declarados
por la zona también se cargan cuando su malla tiene la marca de ocultación
del pase normal.

**Ritz Town** importa las celdas y materiales del archivo `ritz_town.rs` v8,
incluidas ambas capas UV. Con **Load Textures** se cargan los lightmaps
originales cuando están disponibles. Blender los combina con el color base
como una aproximación a la iluminación del cliente.

**Import Grass** carga las posiciones de SpeedGrass desde archivos `.grs` v6.
La extensión genera dos planos cruzados por planta y los agrupa por textura.

**SpeedTree FBX Folder** acepta una carpeta con mallas de Spt2Fbx 1.1 del
mismo datadump. También se detectan FBX del mismo nombre junto al `.spt` o
en su subcarpeta `FBX`. Se importan troncos, ramas, frondas y tarjetas de
hojas con las UV de la conversión, el atlas difuso del cliente y la
transformación de cada árbol de la zona. Si falta una malla convertida, el
importador usa el billboard del cliente cuando está disponible. El viento
y los cambios de nivel de detalle en tiempo real quedan pendientes.

**Import Particle Effects** y **Load Textures** cargan los emisores de los
`.effect.scene.xml`, sus texturas y los actores y luces auxiliares
compatibles. Reproduce la animación en la línea de tiempo de Blender.
**Sprites per Emitter** limita la densidad de las tarjetas animadas. Un
valor de 128 permite los valores de emisión comprobados en las zonas
del datadump original. Blender aproxima los modos de mezcla, el muestreo
de emisiones y el movimiento. Las distorsiones y las restricciones
dinámicas propias del juego pueden requerir ajustes.

**Import Sky** carga las mallas de cielo de la configuración de entorno cuando
**Load Textures** está activo. Usa el preset diurno despejado cuando existe y
contiene mallas de cielo. El cielo, las nubes y la bruma se importan en una
colección Sky con materiales emisivos. La iluminación ambiental y la
animación del clima siguen pendientes.

**Sky Brightness** ajusta la emisión del cielo conservando el tinte de cada
capa. Los volúmenes auxiliares de luz ambiental y oclusión aparecen como
marcadores opcionales.

Login3 importa la cámara de creación de personajes con posición y dirección
del cliente y una focal estimada. Usa el cielo nuboso del cliente con un
ajuste de color y los emisores originales de los braseros.
