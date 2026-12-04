# RaiderZ Maps and ELU/ANI

## English

RaiderZ map importer for Blender 5.2 and later. It loads terrain, map objects, referenced ELU models and ANI animations, vegetation, and supported particle effects from your extracted RaiderZ data.

1. Download `raiderz_map_importer-1.5.2.zip` from the [v1.5.2 release](https://github.com/moises4863/raiderz-map-importer/releases/tag/v1.5.2).
2. In Blender, go to **Edit → Preferences → Add-ons → Install from Disk** and select the ZIP as downloaded.
3. Use **File → Import → RaiderZ Map (.zone.xml)** and select a zone file. Set **RaiderZ Data Folder** to your extracted `Data` directory if Blender cannot detect it.
4. For 3D trees, download and extract `RaiderZ_SpeedTree_FBX.zip`. Point **SpeedTree FBX Folder** at the folder containing the 150 FBX files.

The importer was tested with 76 zone files. File availability depends on your local datadump. Check the **import report** in Blender’s Text Editor for missing resources in each zone. The bundled ELU and ANI readers are adapted from [Rahul Shekhawat’s Blender importer](https://github.com/rahulshekhawat/blender-elu-ani-importer). See [LICENSE](LICENSE) for the GPL terms.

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
