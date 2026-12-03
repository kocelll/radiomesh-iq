#pragma once
#include "mesh_text.hpp"
QList<MeshChannel> loadMeshtasticChannels(const QString& path);
QByteArray meshtasticKey(QString value);
quint8 meshtasticChannelHash(const MeshChannel& channel);
class MeshtasticDecoder {
public:
    explicit MeshtasticDecoder(QList<MeshChannel> channels):channels_(std::move(channels)){}
    QJsonObject enrich(QJsonObject record)const;
private:QList<MeshChannel> channels_;
};
